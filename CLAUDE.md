# Regras para o Claude Code neste repositório

## Idioma e estilo
- Responda sempre em **português do Brasil**: direto, prático, sem enrolação.
- Antes de mudanças grandes, diga o plano em poucas linhas; em decisões, dê uma recomendação.
- Seja honesto com números: **nunca invente** FPS, precisão ou consumo. Sem medição, escreva "pendente".

## Como trabalhar
- Siga as fases de `docs/PLANO.md` (F0 → F8). **Pare ao fim de cada fase**, mostre os resultados
  (comandos rodados, números, o que falhou) e espere o "ok" antes da próxima.
- Cada fase termina com `pytest` passando e uma nota curta no README (seção "Status por fase").
- Um commit por fase ou por entrega lógica, com mensagem em português. Não faça push sem pedir.
- Prefira soluções simples. Não adicione dependências pesadas (Re-ID, MediaPipe, ResNet extra)
  sem um teste mostrando ganho que justifique.
- O motor de eventos (`src/opsvision/events/`) deve continuar em Python puro e testável sem vídeo.
  Toda regra nova ganha teste com sequência sintética em `tests/test_engine.py`.
- Todo evento carrega `confidence` e evidência em `details`. Métrica de baixa confiança = "estimado".
- O detector fica atrás do `Protocol Detector`; nada fora de `vision/` importa `ultralytics`/`torch`.

## Mac (Apple Silicon)
- Ambiente: `uv venv --python 3.12 && source .venv/bin/activate && uv pip install -e ".[vision,dev]"`.
- Dispositivos: `--device mps` (GPU) ou modelo `.mlpackage` (Core ML / Neural Engine). Compare com CPU.
- MacBook Air não tem ventoinha: analise 2–5 quadros/s e meça queda de FPS em 30 min (`opsvision bench --sustained-minutes 30`).

## Privacidade e segurança (inegociável)
- **Nada de reconhecimento facial, biometria, Re-ID por aparência** ou guardar recortes de pessoas.
- IDs de track são efêmeros. Indicadores por salão/turno, **nunca por funcionário**.
- **Nunca commitar**: vídeos, imagens de pessoas, bancos `.sqlite3`, `tracks.jsonl`, pesos (`.pt`, `.mlpackage`),
  `.venv`, configs reais de câmera (`config/cameras/*.yaml` exceto `exemplo.yaml`), credenciais. Confira `git status` antes de commitar.
- Não copiar código, vídeos ou imagens dos repositórios de referência para cá; eles ficam em `~/dev/refs/` (scripts em `scripts/`).
- API e painel só em `127.0.0.1` (não tem login).
- Credenciais de câmera (RTSP, F8) só por variável de ambiente ou Keychain, nunca no YAML nem em log.
- Pesos só de fontes oficiais; `torch.load` sempre com `weights_only=True`.
- Não escrever nomes reais de estabelecimentos no repositório: use "Local A" e "Local B".
