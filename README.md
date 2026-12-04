# vision-restaurants

Prova de conceito **local** de inteligência operacional para restaurantes. Uma câmera fixa (ou um vídeo gravado) vira:

- estado de cada mesa (livre, ocupada, aguardando limpeza);
- tempo de permanência e rotatividade;
- espera até o 1º atendimento;
- entrega estimada;
- tempo no caixa;
- alertas.

Tudo isso aparece num painel no navegador.

Alvo: **MacBook Air M4 (Apple Silicon)**, com processamento 100% local.

> **Privacidade:** sem reconhecimento facial, sem biometria e sem Re-ID por aparência. Os IDs de pessoas são efêmeros e reiniciam a cada execução. O banco guarda só eventos agregados por mesa, nenhuma imagem. A API escuta apenas em `127.0.0.1`.

O planejamento completo (auditoria dos repositórios de referência, arquitetura, fases e critérios) está em [`docs/PLANO.md`](docs/PLANO.md).

## Status por fase

Legenda:

- ✅ **implementado e testado** em Linux/CPU (testes automatizados + execução ponta a ponta);
- ⏳ **pendente no Mac** (só dá para medir lá);
- 🧪 **experimental** (falta validar com vídeo próprio).

| Fase | O quê | Status |
|---|---|---|
| F0 | Rodar as referências (DineAssist, Monitoring-Project) no Mac | ⏳ scripts prontos em `scripts/` |
| F1 | Benchmark CPU × MPS × Core ML, teste de calor | ⏳ ferramenta pronta (`opsvision bench`), **nenhum número do Mac ainda** |
| F2 | Vídeos encenados + ground truth | ⏳ roteiro em [`docs/ROTEIRO_GRAVACAO.md`](docs/ROTEIRO_GRAVACAO.md) |
| F3 | Núcleo de ocupação (vídeo → detector → zonas → motor → SQLite → relatório) | ✅ código e testes; 🧪 metas de precisão dependem da F2 |
| F4 | Funcionário × cliente, visitas, 1º atendimento | ✅ código e testes; 🧪 |
| F5 | Caixa, entrega (perfis `balcao_entrega_mesa` e `misto`) | ✅ código e testes; 🧪 entrega é **estimada** |
| F6 | Dashboard local (vídeo + overlay, mesas, KPIs, histórico, editor de zonas) | ✅ testado no Chromium |
| F7 | Relatórios, alertas, CSV | ✅ básico (`opsvision report`); picos por hora exigem `--media-start` |
| F8 | Câmera ao vivo (RTSP) | ❌ não iniciado |

**O que foi medido de verdade até agora** (container Linux, CPU, **não é o Mac**):

- Vídeo de exemplo do DineAssist (10 s, 1280×720) analisado a 3 quadros/s:
  - 30 quadros;
  - ~2,8× tempo real;
  - detecção p50 ≈ 45 ms;
  - ~1 GB de RAM;
  - 18 pessoas atribuídas às mesas.
- Com os limiares padrão o vídeo é curto demais para gerar sessões (a chegada exige 15 s). Com limiares curtos, o motor gerou os eventos esperados.
- Esses números só servem para mostrar que o caminho funciona. **O desempenho no M4 (MPS/Core ML, calor) ainda precisa ser medido na F1.**

## Instalar (Mac)

```bash
brew install uv ffmpeg
```

```bash
git clone https://github.com/lucasim4s/vision-restaurants.git ~/dev/vision-restaurants && cd ~/dev/vision-restaurants
```

```bash
uv venv --python 3.12 && source .venv/bin/activate && uv pip install -e ".[vision,dev]"
```

```bash
pytest
```

O extra `vision` instala Ultralytics + torch (~1–1,5 GB). Sem ele, os testes, a API e o painel funcionam normalmente; só a análise de vídeo fica indisponível. O peso `yolo26n.pt` é baixado na primeira execução para `models/`, que está no `.gitignore`.

## Usar

### 1. Desenhar as zonas da câmera

Copie `config/cameras/exemplo.yaml` para `config/cameras/<sua_camera>.yaml` (fora do git, ver `.gitignore`). Escolha o perfil do local:

- `balcao_entrega_mesa`: pedido no caixa e entrega na mesa (Local A);
- `misto`: garçom na mesa + balcão (Local B).

As coordenadas são **normalizadas (0–1)**, então valem para qualquer resolução da mesma câmera. Zonas de mesa devem incluir as cadeiras. Também dá para desenhar as zonas no painel: botão **Editar zonas**.

Tipos de zona:

| Tipo | Uso |
|---|---|
| `table` | mesa (com as cadeiras) |
| `counter` | caixa/balcão: tempo de pedido e ligação caixa → mesa |
| `staff_only` | atrás do balcão/cozinha: quem passa aqui é funcionário |
| `aisle` | corredor (informativo) |

### 2. Analisar um vídeo

```bash
opsvision run --config config/cameras/minha_camera.yaml --video ~/Movies/teste.mp4 --device mps
```

Opções úteis:

- `--fps 3`: quadros analisados por segundo; 2–5 bastam e reduzem calor;
- `--model yolo26s.pt`;
- `--image-size 960`;
- `--start 60 --max-seconds 300`;
- `--media-start 2026-12-05T19:00:00`: data/hora real do início do vídeo, para picos por hora.

### 3. Ver o painel

```bash
opsvision serve --config config/cameras/minha_camera.yaml
```

Abra http://127.0.0.1:8765. O painel funciona em dois modos:

- **Replay:** vídeo com caixas e zonas sobrepostas, estado das mesas no instante do vídeo, KPIs e histórico filtrável.
- **Ao vivo:** com `opsvision run` rodando em outro terminal, o painel atualiza a cada ~1 s via SSE e tem o botão **Confirmar limpeza**.

A documentação da API fica em `/api/docs`.

### 4. Relatório, comparação e benchmark

```bash
opsvision report --csv data/eventos.csv
```

```bash
opsvision compare --truth data/gt/video1.csv --tolerance 10
```

```bash
opsvision bench --video ~/Movies/teste.mp4 --models yolo26n.pt,yolo26s.pt --sizes 640,960 --devices cpu,mps --fps 2,5 --seconds 60
```

```bash
opsvision bench --video ~/Movies/teste.mp4 --devices mps --sustained-minutes 30
```

```bash
opsvision export-coreml --model yolo26n.pt
```

Depois da exportação, use `--model yolo26n.mlpackage` no `run`/`bench`.

## Como funciona

```
vídeo ─► VideoSource (amostra N quadros/s) ─► Detector (YOLO + ByteTrack) ─► Zonas (sobreposição bbox × polígono)
      ─► Papéis (staff_only / circula entre mesas / correção manual) ─► Motor de eventos (FSM por mesa)
      ─► SQLite (WAL) ◄─► API FastAPI + painel HTML/JS
```

- **Motor de eventos** (`src/opsvision/events/engine.py`):
  - Python puro e determinístico, testado com sequências sintéticas.
  - FSM não linear por mesa (`unknown → free ⇄ occupied → needs_cleaning → free`) com debounce de chegada/saída.
  - O horário de início e fim é retroativo: vale o momento em que a presença realmente começou ou acabou.
  - Mesa já ocupada no início do vídeo vira sessão "censurada", sem horário de chegada inventado.
  - Cada evento tem **confiança** e **evidência** (`details`). Métricas com confiança < 0,75 aparecem como "estimado".
- **Entrega:**
  - perfil `balcao_entrega_mesa`: 1ª visita de funcionário após o cliente sentar, reforçada se aparecem objetos novos na mesa;
  - perfil `misto`: só quando aparecem objetos novos.

  É **estimada**: o PDV/senha seria a fonte confiável.
- **Detector** atrás de um `Protocol` (`vision/detector.py`): dá para trocar o Ultralytics (AGPL) sem mexer no resto.

## Licenças e terceiros

- Este repositório **ainda não tem arquivo LICENSE**, então vale o padrão "todos os direitos reservados".
- **Ultralytics (código e pesos YOLO) é AGPL-3.0.** Uso local e privado é ok. Uso comercial em que outras pessoas acessam o sistema pela rede exige abrir o código ou ter licença comercial. Por isso o detector fica atrás de uma interface; a F1 deve avaliar uma alternativa Apache-2.0.
- Trechos adaptados de projetos MIT estão em [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Os repositórios de referência **não** são copiados para cá: os scripts da F0 clonam nos commits auditados.
- Vídeos de pessoas reais **nunca** entram no git (bloqueados no `.gitignore`). Antes de gravar em estabelecimento real, siga as observações de LGPD em `docs/PLANO.md` §10.

## Estrutura

```
config/cameras/        YAML por câmera (só exemplo.yaml é versionado)
src/opsvision/         io · vision · zones · roles · events · metrics · storage · api · web · eval · cli
tests/                 motor, zonas, papéis, métricas, banco, pipeline (detector falso), API, comparação
scripts/               F0 no Mac (DineAssist e Monitoring-Project)
docs/                  plano e roteiro de gravação
data/                  saídas locais (banco, tracks, CSV) — fora do git
```
