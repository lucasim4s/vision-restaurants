# Inteligência Operacional para Restaurantes — Auditoria + Plano (PoC no Mac M4)

> Documento de planejamento original (dez/2026), com auditoria dos repositórios de referência.
> Os nomes dos estabelecimentos foram trocados por **Local A** e **Local B**. O status atual de cada fase está no README.

## Contexto

O objetivo é uma prova de conceito local (MacBook Air M4, 24 GB, macOS) que use imagens de câmera para medir ocupação, atendimento, entrega e gargalos. Os pontos de partida são dois repositórios de referência. Os primeiros locais de teste no futuro serão:

- **Local A**: pedido no balcão/caixa e entrega na mesa.
- **Local B**: pedido com garçom na mesa **e** no balcão (misto).

Ainda **não há vídeos próprios**. O objetivo desta etapa é entender o que os repositórios realmente fazem, onde eles falham e qual é o caminho mais curto e verificável para um sistema próprio melhor.

Como a auditoria foi feita: os dois repositórios foram clonados (só leitura, `--depth 1`) no container desta sessão. Li o código-fonte principal, os bancos SQLite e os relatórios que vêm salvos no repo. Nada foi instalado nem executado no Mac.

- DineAssist: commit `e37bf78` (03/11/2026)
- Monitoring-Project (Restaurant CCTV): commit `9c45a62` (13/07/2026)

---

## 1. Auditoria técnica

### 1.1 DineAssist (Akashchalla/DineAssist) — MIT

**Arquitetura (≈3,6 mil linhas, bem organizada):**

| Peça | Arquivo | O que faz de verdade |
|---|---|---|
| Mapeamento | `scripts/map_tables.py` | Janela OpenCV para desenhar polígonos por mesa. Salva JSON com `frame_size`, valida polígonos (sem arestas cruzadas). |
| Detecção + tracking | `scripts/detect_people.py` | Ultralytics **YOLO26n** (só a classe `person`) + **ByteTrack**. Cada pessoa vai para a mesa com **maior sobreposição da bbox com a máscara do polígono** (padrão ≥15%). Processa **todos os frames**, imgsz 960, CPU por padrão (`--device mps` opcional). |
| Estado | `backend/state.py` | Máquina de estados `free → occupied → needs_cleaning → free` com *debounce* (2 s chegada, 3 s saída), tempo de mídia vs. relógio real, detecção de fonte "stale", alerta de "não atendido". Eventos em SQLite (WAL). |
| API | `backend/api.py` | FastAPI local (127.0.0.1), sem autenticação, validação via Pydantic. |
| Dashboard | `dashboard/` | Streamlit com planta animada (componente JS próprio). Faz polling da API a cada 2 s. |
| Extras fora do escopo | `backend/waitlist.py`, `web/`, `api/chat.js` | Fila de espera com push via **ntfy.sh** (envia o nome do cliente a um serviço público). Demo web na Vercel com **estados ilustrativos**. Chat que chama um serviço de terceiros ("Twinly", via Supabase). |
| Testes | `tests/` + CI | Testes unitários reais (geometria, estado, API, dashboard) e GitHub Actions. |

**Implementado vs. simulado vs. só mencionado:**

- **Implementado:** detecção de pessoas, atribuição a mesas, ocupado/livre/precisa limpar, tempo sentado, alerta de "não cumprimentado", histórico de eventos, API e dashboard.
- **Depende de ação manual:** distinguir funcionário de cliente (marcar o ID do track pela API), confirmar cumprimento e confirmar limpeza. "Limpeza" automática é só "um funcionário marcado entrou na zona vazia".
- **Simulado:** o site público (`web/demo.json`), cujos estados são declaradamente ilustrativos.
- **Não existe:** pedidos, entrega de comida, objetos, relatórios de pico e rotatividade. O README admite isso.

**Limitações e bugs:**

1. Não tem classificação funcionário/cliente: qualquer pessoa que passa conta como cliente se ficar ≥2 s na zona.
2. *Debounce* curto (3 s de ausência → "precisa limpar"): uma oclusão comum gera falsa saída.
3. Coordenadas em pixels exigem a **mesma resolução** do mapa, e uma mudança de ângulo não é detectada.
4. O estado inteiro do run é um JSON regravado a cada frame (`UPDATE runs SET payload`). Ok para demo, ruim para horas de operação.
5. Processar todos os frames em 960 px na CPU é pesado demais para MacBook Air (refrigeração passiva).
6. O vídeo de exemplo tem só **10 s** (240 frames) e não cobre um ciclo de mesa.

**Compatibilidade com o Mac:** boa. O README foi escrito para macOS e o `--device mps` é suportado. O único ponto a verificar são as wheels arm64 de `lap==0.5.13`.

### 1.2 Restaurant CCTV / Monitoring-Project (SriDesiyan) — MIT

**Arquitetura (≈13 mil linhas de Python, metade em `scratch/`):**

| Peça | Arquivo | O que faz de verdade |
|---|---|---|
| Orquestração | `analytics/pipeline.py` (1.068 linhas, monolito) | Loop por frame: tracking → papel (garçom/cliente) → pose → FSM → 3 bancos SQLite + CSVs + vídeo anotado. |
| Tracking | `analytics/tracking/person_tracker.py` | YOLOv8n + BoT-SORT. ResNet50 (ImageNet) e **OSNet (MSMT17)** para Re-ID. |
| Papel garçom | `person_tracker.py:153-232` | Heurística HSV "camisa branca + calça escura" **ou** similaridade com embeddings médios de garçom. Os arquivos `waiter_average_embedding.pt` e `server_average_embedding.pt` **não estão no repo**, então na prática só a heurística de cor funciona. |
| Pedido / entrega | `analytics/tracking/serving_detector.py` | MediaPipe Pose sobre o recorte do garçom + YOLO COCO (copo, tigela, sanduíche, hot dog…) + cor perto do pulso. |
| FSM | `analytics/fsm/table_fsm.py` | Ciclo linear `EMPTY→OCCUPIED→ORDER_TAKEN→WAITING_FOR_FOOD→FOOD_SERVED→DINING→CUSTOMER_LEFT→DIRTY→CLEAN→EMPTY`. |
| Limpeza | `analytics/cleanliness/plate_detector.py` | ResNet50 ImageNet classificando o **retângulo inteiro da mesa** (índices de prato/copo/garrafa). |
| ROI | `analytics/roi/` | Ferramenta manual, calibração com marcador **ArUco** e auto-ROI por **DBSCAN** de pontos de permanência. |

**Como ele "detecta" pedido e entrega (a parte que mais interessa):**

- **Pedido anotado** = os dois pulsos próximos (distância normalizada < 0,35 no recorte), sustentado em ≥65% de uma janela de 3 s, com o garçom a < 600 px do centro da mesa. **Não há bloco, caneta nem escrita**, só o gesto. Braços cruzados, mexer no celular ou segurar uma bandeja disparam igual.
- **Entrega** = soma de pesos: comida do YOLO perto do garçom (+0,40), pulso a <60 px de comida (+0,50), região branca ou escura perto do pulso (+0,35) e pulso acima do ombro/cotovelo (+0,15). Aceita a partir de **0,50**, com o pulso a <400 px do centro da mesa e a mesa em `WAITING_FOR_FOOD`.

**Achados concretos (código + dados salvos no próprio repo):**

1. **A guarda de "prato na mesa" está desligada:** `plate_ok = True  # Relaxed` em `pipeline.py` (~l.420). Além disso, `plate_in_roi=... or is_serving_for_fsm` repassa o próprio sinal de serviço como prova.
2. **Docstring ≠ código** em `serving_detector.py`. A docstring diz limiar 0,60 e que "cor sozinha não basta". O código usa **0,50**, e **cor perto do pulso (0,35) + braço levantado (0,15) = 0,50** confirma entrega **sem nenhum alimento detectado**. O parâmetro `hands_detector` nem é usado.
3. **A FSM linear perde eventos.** Sem `ORDER_TAKEN` detectado, a entrega nunca é registrada. Só existe uma entrega por sessão. No *warm-up*, uma mesa já ocupada é marcada como `WAITING_FOR_FOOD` com **horário de pedido inventado** (o primeiro frame).
4. **O "tempo de limpeza" é um artefato.** `DIRTY→CLEAN` acontece quando não se vê louça após 10 s (ou após 30 min). Nos dados salvos, **todo DIRTY dura exatamente 10,0 s e todo CLEAN 5,0 s**, ou seja, os valores das constantes, não medições.
5. **Os dados salvos contradizem o README.** `restaurant_analytics.db` tem 16 `OCCUPIED`, 15 `CUSTOMER_LEFT_BEFORE_ORDER`, **1** `ORDER_TAKEN` e **0** `FOOD_SERVED`. `serving_events` está **vazio**. As sessões duram 8–20 s, o que indica *flicker* de ocupação.
6. **Relatório "PASS" enganoso:** `outputs/Hotet_Test_1_report.txt` registra 0 clientes, 0 garçons e **1,33 FPS em RTX 2050** processando 1 a cada 5 frames.
7. Os limiares são **em pixels fixos** (600, 400, 180, 60, 45 px), então o comportamento muda com a resolução e a distância da câmera.
8. É pesado: YOLO + 2× ResNet50 + OSNet + MediaPipe Pose + Hand carregados juntos. O YOLO de comida roda no frame inteiro sempre que há garçom.
9. O `requirements.txt` está **incompleto**: faltam `mediapipe`, `sqlalchemy`, `psutil`, `gdown`, `certifi`. Pesos e vídeos estão em **Git LFS** (no clone vêm só os ponteiros). O vídeo citado no README não está no repo. Os padrões são `--start 1500 --end 1600`, contradizendo o README (0–120).
10. Sem testes automatizados reais: `tests/` e `scratch/` são scripts. Bancos `.db` e CSVs estão commitados, com código duplicado em `scratch/`.
11. **Privacidade:** `similarity-output2/` traz **≈10,2 mil recortes de pessoas reais** (417 MB). O Re-ID por aparência (OSNet) gera assinatura visual persistente de indivíduos.
12. **Segurança:** `torch.load` em arquivos externos sem `weights_only` (risco de execução de código via pickle) e troca global do contexto SSL em `classify/`.

**Compatibilidade com o Mac:** `get_device()` escolhe MPS automaticamente, e `nvidia-smi` só roda com CUDA. MediaPipe Tasks roda em CPU no macOS (aceleração por GPU no Mac: verificar). O bloqueio real está nos LFS e nas dependências faltando, não na plataforma.

---

## 2. Comparação de funcionalidades

Legenda: ✅ implementado e funcional · ⚠️ implementado com baixa confiabilidade · 🖐 manual · 🎭 simulado · ❌ ausente

| Funcionalidade | DineAssist | Restaurant CCTV |
|---|---|---|
| Mesa livre/ocupada | ✅ (debounce curto) | ⚠️ (flicker nos dados salvos) |
| Nº de clientes por mesa | ✅ contagem por frame | ✅ contagem |
| Tempo de permanência | ✅ | ⚠️ (sessões curtas e falsas) |
| Precisa limpar / limpeza | 🖐 / proxy de entrada de funcionário | ⚠️ (tempo = constante) |
| Funcionário vs. cliente | 🖐 marcação manual de ID | ⚠️ cor da roupa |
| Primeiro atendimento | ⚠️ depende da marcação manual | ⚠️ `waiter_metrics.csv` (1 registro) |
| Pedido feito | ❌ | ⚠️ gesto de pulsos |
| Entrega de comida | ❌ | ⚠️ 0 eventos registrados |
| Pedido → entrega | ❌ | ⚠️ depende dos dois acima |
| Rotatividade / taxa de ocupação | ❌ (dados existem) | ⚠️ parcial |
| Picos / relatórios | ❌ | ⚠️ CSV + `summary.json` (vazio no repo) |
| Alertas | ✅ não atendido / limpar | ⚠️ timeouts da FSM |
| Dashboard | ✅ Streamlit + 🎭 site | ❌ só overlay no vídeo |
| Testes | ✅ unitários + CI | ❌ |

**Síntese:** o DineAssist é **engenharia sólida com pouca visão computacional**. O Restaurant CCTV tem **mais ambição em visão computacional, mas baixa confiabilidade comprovada**. A parte de pedido/entrega não deve ser reaproveitada como está; vale só como fonte de ideias.

---

## 3. Compatibilidade com o MacBook Air M4

- **Detecção:** Ultralytics roda com `device="mps"` e exporta para **Core ML** (`format="coreml"`), que pode usar o Neural Engine, com melhor eficiência e menos calor. O YOLO26 não usa NMS, o que simplifica a exportação. Comparar CPU × MPS × Core ML na Fase 1.
- **Refrigeração passiva:** o maior ganho é **não processar todos os frames**. Eventos de restaurante duram minutos, então **2–5 FPS de amostragem** bastam para ocupação e interações. Isso reduz o custo em 5–12× em relação a 24–30 FPS.
- **Memória:** YOLO26n/s + ByteTrack fica bem abaixo de 2 GB. Os 24 GB sobram. Evitar carregar ResNet50/OSNet/MediaPipe sem necessidade comprovada.
- **Python:** 3.12 (melhor cobertura de wheels arm64 para torch, mediapipe e opencv; confirmar mediapipe no momento da instalação). Usar um ambiente isolado por projeto.
- **Decodificação:** OpenCV (AVFoundation/FFmpeg) basta para a PoC. Decodificação por hardware (VideoToolbox via PyAV) só se o benchmark mostrar gargalo de decode.
- **Medição:** `psutil` (CPU/RAM). `sudo powermetrics` (opcional) para potência de CPU/GPU/ANE e *throttling*.

---

## 4. Principais limitações (o que imagem sozinha não resolve)

| Evento | Viabilidade só por câmera fixa | Por quê | Alternativa |
|---|---|---|---|
| Ocupação, permanência, rotatividade | **Alta** | Pessoa sentada em zona é um sinal forte | — |
| Nº de clientes | **Média** | Oclusão entre clientes | Mediana em janela de tempo |
| Funcionário vs. cliente | **Média** | Sem uniforme padronizado, a cor falha | Zonas exclusivas de funcionário (atrás do balcão/cozinha) + comportamento (circula entre mesas) + correção manual |
| Visita de funcionário à mesa | **Média** | Depende do item acima | — |
| **Entrega (Local A)** | **Média** | Pedido no caixa, então a **1ª visita de funcionário após o cliente sentar** é quase sempre a entrega. Pode ser reforçada pelo aparecimento de objetos COCO na mesa (`hot dog`, `sandwich`, `cup`, `bowl`, `bottle`) | Botão/senha no caixa ou integração com PDV (futuro) |
| **Pedido no caixa (Local A / balcão do Local B)** | **Média** | Permanência na zona do caixa é observável. Ligar essa pessoa à mesa exige o mesmo track atravessando o salão na mesma câmera | Horário do pedido vindo do PDV ou da senha |
| **Pedido com garçom (Local B)** | **Baixa** | Distinguir "anotar pedido" de "conversar" por pose é frágil (vide o Restaurant CCTV) | Tratar como "interação"; classificar só a entrega por objeto novo na mesa |
| Pedido → entrega | **Local A: Média-baixa · Local B: Baixa** | Depende da ligação caixa→mesa | Horário do PDV/senha + entrega detectada |
| Limpeza | **Média-baixa** | "Sem louça visível" ≠ limpo | Funcionário na mesa vazia + objetos sumindo + confirmação manual opcional |
| Picos, médias, gargalos, alertas | **Alta** (derivados) | Saem do histórico de eventos | — |

Regra de projeto: **todo evento carrega evidências e nível de confiança**. Métricas derivadas de eventos de baixa confiança aparecem como "estimado" ou "experimental", nunca como fato.

---

## 5. Estratégia de instalação e execução local (Mac)

Estrutura de pastas no Mac (as referências ficam **fora** do projeto próprio e nunca são editadas):

```
~/dev/refs/DineAssist/            # clone original, intocado
~/dev/refs/Monitoring-Project/    # clone original, intocado
~/dev/vision-restaurants/            # projeto próprio
```

Ferramentas base (uma vez):

```bash
brew install uv git-lfs ffmpeg
```

```bash
uv python install 3.12
```

DineAssist (o roteiro do próprio README funciona no Mac):

```bash
git clone https://github.com/Akashchalla/DineAssist.git ~/dev/refs/DineAssist
```

```bash
cd ~/dev/refs/DineAssist && uv venv --python 3.12 && source .venv/bin/activate && uv pip install -r requirements.txt
```

```bash
python -m unittest discover -s tests -v
```

```bash
python scripts/detect_people.py --headless --report /tmp/dine_cpu.json --device cpu
```

```bash
python scripts/detect_people.py --headless --report /tmp/dine_mps.json --device mps
```

Monitoring-Project (rodar a partir de **uma cópia**, porque ele grava `.db`/CSV dentro do repo):

```bash
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/SriDesiyan/Monitoring-Project.git ~/dev/refs/Monitoring-Project
```

```bash
cd ~/dev/refs/Monitoring-Project && git lfs pull --include="yolov8n.pt,embedding/*.pth,*.mp4"
```

(Se a cota de LFS do autor estiver esgotada: baixar `yolov8n.pt` pela Ultralytics, os pesos OSNet pelo *model zoo* do torchreid e usar um vídeo nosso.)

```bash
cp -R ~/dev/refs/Monitoring-Project ~/dev/refs/Monitoring-Project-run && cd ~/dev/refs/Monitoring-Project-run && uv venv --python 3.12 && source .venv/bin/activate
```

```bash
uv pip install -r requirements.txt mediapipe sqlalchemy psutil
```

```bash
python analytics/roi/roi_tool.py
```

```bash
python analytics/pipeline.py --video <video.mp4> --tables analytics/config/tables.json --start 0 --end 120 --frame-step 3 --use-fsm --out outputs/mac_run.mp4
```

Os comandos exatos do `roi_tool` e os nomes de arquivo serão confirmados na execução. Qualquer bloqueio vira registro, não gambiarra no código original.

Espaço estimado: ≈1–1,5 GB por ambiente com torch, mais o repo Monitoring (≈0,5 GB) e LFS. Total < 6 GB.

---

## 6. Plano de testes independentes

### 6.1 Fontes de vídeo (não há gravações ainda)

1. **Exemplo do DineAssist** (10 s): teste de fumaça de detecção e de desempenho.
2. **Vídeos LFS do Monitoring-Project** (se baixarem): uso local apenas, sem redistribuir (são filmagens de pessoas reais).
3. **Vídeos encenados por você (principal):** iPhone fixo a 2–2,5 m de altura, em diagonal, imitando CCTV, numa mesa de casa com 2–4 amigos. Seguir um **roteiro com horários conhecidos**: chegar, sentar, "pedido", "entrega" com prato/lanche, sair, limpar. Gravar variações: luz natural × noite × contraluz, oclusão proposital (alguém para na frente), 2 ângulos. Assim o *ground truth* sai do próprio roteiro.
4. **Vídeos públicos de CCTV de restaurante:** só para avaliação qualitativa local, respeitando direitos autorais (sem redistribuir).
5. Depois: trechos autorizados do Local A / Local B (ver seção 9).

### 6.2 Ground truth

Um CSV por vídeo: `t_inicio, t_fim, mesa, tipo_evento, n_pessoas`, anotado a partir do roteiro ou assistindo o vídeo. Meta inicial: **≥30 eventos de cada tipo principal** (ocupação, visita de funcionário, entrega, saída).

### 6.3 Métricas objetivas (script `eval/compare.py`)

| Dimensão | Métrica |
|---|---|
| Estado da mesa | % de concordância por segundo (livre/ocupada) |
| Nº de pessoas | erro absoluto médio por mesa, amostrado a cada 5 s |
| Eventos | precisão e recall com tolerância de ±10 s; FP/FN por tipo |
| Tempos | erro absoluto médio e p90 (início/fim de sessão, chegada→1ª visita, sentar→entrega) |
| Desempenho | FPS de processamento, fator de tempo real, latência p50/p95 por etapa |
| Recursos | RSS máximo, CPU %, potência de GPU/ANE (`powermetrics`, opcional) |
| Estabilidade e calor | 30–60 min contínuos: queda de FPS ao longo do tempo, crescimento de memória, crashes |
| Robustez | mesma bateria por condição: oclusão, ângulo, iluminação, lotação |

Os dois repositórios rodam **separadamente** nos mesmos vídeos, e o resultado vai para uma planilha comparativa (CSV). Nenhuma integração antes disso.

### 6.4 Critério objetivo: reaproveitar × reconstruir

Um componente é **reaproveitado** se cumprir **todos** os itens abaixo:

- (a) a licença permite;
- (b) atinge a meta da etapa nos nossos vídeos;
- (c) é testável isoladamente (sem estado global, sem I/O misturado);
- (d) não tem constantes em pixels ou resolução fixa;
- (e) roda na meta de desempenho do Mac.

Falhou em (b) ou (e): **reconstruir**. Falhou só em (c) ou (d): **adaptar**.

---

## 7. O que reaproveitar

| Origem | Item | Decisão |
|---|---|---|
| DineAssist | Validação de polígono e lógica de máscara/sobreposição (`map_tables.validate_polygon`, `TableZones.match`) | **Adaptar** (coordenadas normalizadas 0–1) |
| DineAssist | Padrões do `state.py`: debounce, tempo de mídia × relógio, fonte "stale", "não observado ≠ livre", log de eventos imutável | **Reaproveitar o conceito e partes do código** |
| DineAssist | Validação da API (Pydantic), bind só em 127.0.0.1, CSV com escape de fórmulas | **Reaproveitar** |
| DineAssist | Estilo de testes unitários | **Reaproveitar** |
| Restaurant CCTV | Timers de negócio (cliente, espera, refeição) | **Conceito** (com FSM não linear) |
| Restaurant CCTV | Janela deslizante com taxa de aceitação e tolerância a falhas (`gesture_window`) | **Conceito** para suavizar sinais ruidosos |
| Restaurant CCTV | Lista de classes COCO de comida/louça (inclui `hot dog` e `sandwich`) | **Reaproveitar** |
| Restaurant CCTV | Auto-ROI por DBSCAN de permanência; calibração ArUco | **Ideia para depois** (sugestão de zonas) |
| Ambos | Waitlist/ntfy, chat Twinly, site Vercel, Re-ID OSNet, galeria de recortes, ResNet50 de pratos, heurística de pulsos, monolito `pipeline.py` | **Descartar** |

O reaproveitamento de código MIT mantém o aviso de copyright original em `THIRD_PARTY_NOTICES.md`.

---

## 8. Arquitetura proposta (projeto próprio)

**Princípios:** um processo de visão e um processo de API/UI, comunicando **via SQLite (WAL)**, sem HTTP entre eles. Motor de eventos em **Python puro e determinístico**, testável sem vídeo. Nenhuma imagem é persistida por padrão.

```
vision-restaurants/
├── pyproject.toml / uv.lock
├── config/cameras/<camera>.yaml      # zonas normalizadas, papéis das zonas, limiares em segundos
├── src/opsvision/
│   ├── io/video_source.py            # arquivo agora; RTSP depois. Amostragem por FPS-alvo
│   ├── vision/detector.py            # interface Detector + impl. Ultralytics (MPS/Core ML)
│   ├── vision/tracker.py             # ByteTrack; IDs efêmeros por execução
│   ├── zones/zones.py                # polígonos: mesa, caixa, balcão, cozinha/passa-prato, corredor
│   ├── roles/roles.py                # funcionário × cliente: zona exclusiva > comportamento > correção manual
│   ├── events/engine.py              # FSM por mesa + zona de caixa; eventos com evidência e confiança
│   ├── events/models.py              # dataclasses: Observation, Event, TableSession
│   ├── metrics/compute.py            # ocupação, rotatividade, tempos por etapa, picos, gargalos
│   ├── storage/db.py                 # SQLite: runs, events, table_sessions, metrics_hourly
│   ├── api/app.py                    # FastAPI (127.0.0.1) + SSE para estado ao vivo
│   ├── web/                          # HTML + JS puro + canvas (sem build, sem React)
│   └── eval/{compare.py,bench.py}    # comparação com ground truth + benchmark de hardware
└── tests/                            # engine com sequências sintéticas, zonas, métricas, API
```

**Justificativa das escolhas:**

- **Ultralytics YOLO26 (n/s) + ByteTrack** para a PoC: já validado no DineAssist, com suporte a MPS/Core ML e tracking embutido. Fica **atrás da interface `Detector`** por causa da licença AGPL (ver seção 11). A Fase 1 testa uma alternativa Apache-2.0 (RF-DETR ou D-FINE) no mesmo benchmark.
- **Sem Re-ID, sem MediaPipe, sem ResNet extra** na PoC. Só entram se um teste provar ganho que justifique o custo e o risco de privacidade.
- **FSM não linear e orientada a evidências** (corrige o Restaurant CCTV): uma entrega pode ocorrer sem "pedido" detectado; várias visitas e entregas por sessão; estado `desconhecido` no início, em vez de inventar horário de pedido.
- **Perfis de operação** na configuração: `balcao_entrega_mesa` (Local A) e `misto` (Local B). Isso muda quais regras de evento ficam ativas.
- **SQLite** (já vem com o Python): um arquivo, sem servidor. **FastAPI + HTML/JS puro** em vez de Streamlit: precisamos de `<video>` com overlay sincronizado e de desenhar polígonos com o mouse, o que no Streamlit exige componentes customizados (o DineAssist teve de fazer isso).
- **Overlay sem regravar vídeo:** o worker salva tracks e eventos com timestamp (JSONL compacto, opcional e temporário). O navegador desenha caixas e zonas por cima do vídeo original. Nenhum vídeo anotado é gerado por padrão, o que economiza CPU e disco e ajuda na privacidade.

**Dashboard local (viável, Fase 6):** reprodução do vídeo, detecções sobrepostas, mapa das mesas com estados, cronômetros, histórico filtrável, KPIs e editor visual de zonas (clicar para criar e arrastar vértices), salvando no YAML da câmera.

---

## 9. Roadmap incremental e critérios de aceitação

| Fase | Entrega | Critério de aceitação (verificável) |
|---|---|---|
| **F0 — Referências no Mac** | Clonar, instalar e rodar os dois repos separadamente; relatório de execução | DineAssist: testes passam; detector roda em CPU e MPS no vídeo de exemplo, com FPS/RAM registrados. Monitoring: roda ≥60 s de vídeo **ou** os bloqueios ficam documentados com causa |
| **F1 — Benchmark de hardware** | `eval/bench.py`: YOLO26n/s × 640/960 × CPU/MPS/Core ML × 2/5 FPS de amostragem; mais 1 alternativa Apache | Tabela com FPS, p50/p95, RAM e potência. Configuração escolhida com **fator de tempo real ≥ 1,5** (1 câmera) e **queda de FPS ≤ 25% em 30 min contínuos** |
| **F2 — Dados de teste** | 3–5 vídeos encenados (5–15 min) + CSVs de ground truth | ≥30 eventos anotados por tipo principal; pelo menos 2 ângulos e 2 iluminações |
| **F3 — Núcleo de ocupação** | Fonte de vídeo, detector, tracker, zonas, motor de eventos (mesas), SQLite e relatório CLI | Concordância livre/ocupada ≥ **95%** por segundo; início/fim de sessão com erro médio ≤ **15 s**; **0 sessões falsas < 60 s** nos vídeos de teste; testes unitários do motor com sequências sintéticas |
| **F4 — Papéis e atendimento** | Funcionário × cliente (zonas + comportamento + correção manual), visitas à mesa, chegada→1ª visita, mesas aguardando | Visitas de funcionário: precisão ≥ **80%**, recall ≥ **80%**; chegada→1ª visita com erro médio ≤ **20 s** |
| **F5 — Caixa e entrega** | Zona de caixa (permanência, fila), entrega = 1ª visita pós-sentar (+ objeto novo na mesa), perfis Local A/Local B | Entrega: precisão ≥ **80%**, recall ≥ **70%** no perfil balcão. Se não atingir, a função fica marcada como **experimental** e entra a alternativa manual/senha |
| **F6 — Dashboard local** | API + SSE + página com vídeo, overlay, mapa, timers, histórico, KPIs, editor de zonas | Overlay sincronizado com o intervalo de amostragem; zonas editadas são salvas e recarregadas; atualização de estado < 2 s; funciona offline |
| **F7 — Relatórios e alertas** | Picos por hora, médias por etapa, rotatividade, gargalos, alertas de espera excessiva, exportação CSV | Números do relatório batem com o ground truth dentro das margens da F3–F5; alertas disparam uma vez por ocorrência |
| **F8 — Câmera ao vivo (depois)** | Fonte RTSP com reconexão | 2 h estáveis sem vazamento de memória; queda de câmera ≠ "mesa livre" |

Cada fase termina com testes passando e uma nota curta de resultados (o que funcionou, números e o que fica para depois).

---

## 10. Privacidade, segurança e LGPD (desde a F0)

- Processamento 100% local; API e dashboard só em `127.0.0.1`.
- Sem reconhecimento facial, biometria ou Re-ID por aparência. IDs de track são efêmeros e reiniciam a cada execução.
- O banco guarda apenas eventos agregados (mesa, tipo, horário, contagem, confiança). **Nenhum frame salvo por padrão.** Clipes de depuração são opcionais, com pessoas desfocadas e apagados automaticamente (TTL).
- Indicadores de produtividade só no **nível do salão/turno**, nunca por funcionário.
- Credenciais RTSP (futuro) via variável de ambiente ou Keychain do macOS, nunca no YAML nem em log.
- `torch.load(..., weights_only=True)` e pesos só de fontes oficiais, com hash conferido.
- Antes de gravar nos estabelecimentos: autorização escrita do dono, aviso visível de câmera, finalidade definida, retenção curta e avaliação de base legal e RIPD com profissional (LGPD). Não é aconselhamento jurídico, precisa confirmar.

---

## 11. Riscos técnicos e de licenciamento

**Técnicos:**

| Risco | Mitigação |
|---|---|
| Ângulo/posição das câmeras reais diferente dos testes | Teste encenado com 2+ ângulos; zonas normalizadas; checar o ângulo das câmeras dos locais cedo |
| Funcionário sem uniforme distinguível | Papel por zona exclusiva + comportamento + correção manual; não depender de cor |
| Uma câmera não cobre caixa e mesas | Medir só o que a câmera vê; multi-câmera fica fora da PoC |
| *Throttling* do MacBook Air | Amostragem de 2–5 FPS, Core ML/ANE, teste de 30–60 min na F1 |
| Entrega e pedido não atingirem a meta | Rótulo "experimental" + alternativa manual/senha/PDV no futuro, documentada |
| Excesso de ambição (o problema do Restaurant CCTV) | Fases pequenas com critério numérico; nada avança sem medir |

**Licenciamento:**

| Item | Licença | Risco / ação |
|---|---|---|
| DineAssist, Restaurant CCTV | MIT | Ok reaproveitar mantendo o aviso de copyright |
| **Ultralytics (código e pesos YOLO)** | **AGPL-3.0** | Ok para experimento local privado. **Uso comercial** em que o cliente acessa o sistema pela rede exige abrir o código ou ter licença Enterprise. Mitigação: interface `Detector` e alternativa Apache avaliada na F1 |
| MediaPipe | Apache-2.0 | Ok (não usado na PoC) |
| Pesos OSNet MSMT17 / ResNet50 ImageNet | Datasets com termos de uso para pesquisa | Evitar (não usamos) |
| Pesos treinados em COCO | Anotações CC BY 4.0; imagens com licenças Flickr variadas | Prática comum, mas verificar antes de comercializar |
| Vídeos dos repositórios | Filmagens de pessoas reais, origem não documentada | Só teste local, nunca redistribuir |

---

## Verificação (como saberemos que funcionou)

- **F0:** rodar `python -m unittest` no DineAssist e o detector nos dois devices; anexar os relatórios JSON e os logs de execução do Monitoring.
- **A partir da F3:** `pytest` (motor de eventos com sequências sintéticas, zonas e métricas) e `python -m opsvision.eval.compare --video X --truth X.csv`, que imprime precisão, recall e erros de tempo contra as metas da tabela da seção 9.
- `python -m opsvision.eval.bench` gera a tabela de desempenho e calor da F1.
- Dashboard: abrir `http://127.0.0.1:<porta>`, carregar um vídeo encenado, editar uma zona, recarregar e conferir estados e timers contra o roteiro.

## Próximo passo após aprovação

Começar pela **F0** (instalar e rodar as referências no seu Mac, com os comandos da seção 5) e entregar o relatório de execução antes de escrever qualquer código próprio.

---
