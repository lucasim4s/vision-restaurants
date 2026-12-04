# F2: roteiro de gravação encenada e ground truth

O objetivo é ter vídeos em que **você sabe a resposta certa**, para medir o sistema com números (`opsvision compare`) antes de levar a câmera a um restaurante de verdade.

## Equipamento e posição

- Celular fixo num tripé ou preso na parede, **2–2,5 m de altura, em diagonal**, olhando de cima para as mesas (imitando uma câmera de segurança).
- **Não mexer na câmera** durante a gravação: as zonas valem para um enquadramento só.
- 1080p, 30 fps, horizontal. O sistema analisa só 2–5 quadros/s, mas grave normal.
- Cenário: 1–2 mesas com cadeiras e, se der, uma "bancada" fazendo papel de caixa/balcão, mais uma área "atrás do balcão" que só o "funcionário" usa.
- Pessoas: 2–4 amigos que **autorizaram** a gravação. 1 pessoa faz o funcionário e as outras fazem os clientes.
- Objetos: pratos, copos, lanche/cachorro-quente, garrafa (o detector conhece `cup`, `bottle`, `bowl`, `sandwich`, `hot dog`, `pizza`…).

## Antes de gravar

1. Grave 10 s da cena vazia. Use esse trecho para desenhar as zonas no painel (**Editar zonas**) ou no YAML.
2. Fale a hora em voz alta ou mostre um relógio para a câmera no começo. Isso facilita anotar.
3. Anote o perfil do vídeo:
   - `balcao_entrega_mesa`: pede no caixa e o funcionário leva na mesa;
   - `misto`: o garçom vai à mesa e também há pedido no balcão.

## Roteiro A: pedido no caixa, entrega na mesa (perfil `balcao_entrega_mesa`, ~10 min)

| Momento | Ação |
|---|---|
| 0:00 | Cena vazia, funcionário atrás do balcão |
| 0:30 | Cliente 1 vai ao caixa e fica ~30 s "pedindo" |
| 1:00 | Cliente 1 senta na mesa 1 |
| 1:20 | Cliente 2 senta na mesa 1 |
| 3:00 | Funcionário sai de trás do balcão, leva prato e copo à mesa 1, fica ~5 s e volta |
| 3:00–7:00 | Clientes "comem" e se mexem normalmente. Em um momento, alguém **passa na frente** da mesa por ~5 s (oclusão proposital) |
| 7:00 | Clientes se levantam e saem do enquadramento (objetos ficam na mesa) |
| 8:00 | Funcionário vem, recolhe tudo e volta |
| 8:30–10:00 | Cena vazia |

## Roteiro B: garçom na mesa + balcão (perfil `misto`, ~10 min)

| Momento | Ação |
|---|---|
| 0:30 | 2 clientes sentam na mesa 1 |
| 1:30 | Garçom vai à mesa 1 e fica ~20 s ("anota o pedido") |
| 2:00 | Cliente 3 vai ao balcão, fica ~30 s e senta na mesa 2 |
| 4:00 | Garçom leva lanche e bebida à mesa 1 |
| 5:00 | Garçom leva à mesa 2 |
| 6:00 | Garçom passa perto da mesa 1 sem parar (não é visita) |
| 8:00 | Mesa 1 sai. A mesa 2 fica até o fim do vídeo (sessão aberta no fim) |
| 9:00 | Garçom limpa a mesa 1 |

## Variações (gravar pelo menos)

- **2 ângulos** diferentes (mudar a altura/lado do tripé). Cada ângulo precisa de um YAML de zonas próprio.
- **2 iluminações**: dia (luz natural) e noite (luz artificial). Se der, uma com contraluz (janela atrás).
- Uma gravação com **mesa já ocupada quando o vídeo começa**: o sistema deve marcar "já ocupada no início", sem inventar horário de chegada.
- Uma com **movimento intenso**: várias pessoas passando entre as mesas.

Meta da F2: **≥30 eventos anotados de cada tipo principal**, somando todos os vídeos (sessão, visita, entrega, saída).

## Formato do ground truth (CSV)

Um arquivo por vídeo, por exemplo `data/gt/roteiro_a_dia.csv`. A pasta `data/` fica fora do git.

```csv
tipo,mesa,inicio,fim
caixa,,00:30,
sessao,mesa_1,01:00,07:00
entrega,mesa_1,03:00,
visita,mesa_1,03:00,
atendimento,mesa_1,03:00,
limpeza,mesa_1,08:00,
```

| Campo | Significado |
|---|---|
| `tipo` | `sessao`, `visita`, `entrega`, `limpeza`, `caixa`, `atendimento` (1º atendimento) |
| `mesa` | id da zona igual ao YAML (vazio para `caixa`) |
| `inicio` | segundos (`75.5`) ou `mm:ss` / `hh:mm:ss`, no relógio do vídeo |
| `fim` | só para `sessao`: quando o **último** cliente saiu. Vazio = continua ocupada no fim do vídeo |

Regras de anotação:

- `sessao`: começa quando a **1ª pessoa senta** e termina quando a **última sai** da mesa.
- `visita`: o funcionário **parou** na mesa (≥2 s). Passar reto não conta.
- `entrega`: o momento em que a comida/bebida chega à mesa.
- Linhas começando com `#` no campo `tipo` são ignoradas (servem para comentários).

## Rodar a comparação

```bash
opsvision run --config config/cameras/casa_angulo1.yaml --video ~/Movies/roteiro_a_dia.mp4 --device mps
```

```bash
opsvision compare --truth data/gt/roteiro_a_dia.csv --tolerance 10
```

O relatório mostra, por tipo, precisão, recall e erro de tempo (médio e p90), mais a concordância livre/ocupada segundo a segundo. Compare com as metas da F3–F5 em `docs/PLANO.md` §9.

## Privacidade

- Só grave quem autorizou e avise o que será feito com o vídeo.
- Vídeos ficam no seu Mac. **Nunca** commitar (o `.gitignore` bloqueia `.mp4`, `.mov` etc.).
- Apague os vídeos quando não forem mais necessários para os testes.
