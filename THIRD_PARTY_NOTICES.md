# Avisos de terceiros

Este projeto adapta ideias e pequenos trechos de lógica dos projetos abaixo. Nenhum arquivo,
imagem, vídeo ou peso desses repositórios foi copiado para cá.

## DineAssist — MIT

<https://github.com/Akashchalla/DineAssist> (commit auditado `e37bf78`)

Adaptado em `src/opsvision/zones/geometry.py` (validação de polígonos: orientação e interseção de
segmentos) e `src/opsvision/zones/zones.py` (atribuição de pessoa à mesa por sobreposição
bbox × máscara do polígono). Também inspirou a proteção contra fórmulas na exportação CSV (`cli.py`).

```
Copyright (c) 2026 Akash Challa and the DineAssist team

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE
OR OTHER DEALINGS IN THE SOFTWARE.
```

## Monitoring-Project (Restaurant CCTV) — MIT

<https://github.com/SriDesiyan/Monitoring-Project> (commit auditado `9c45a62`)

Adaptado em `src/opsvision/vision/detector.py` (lista de classes COCO de comida/louça usada como
evidência de entrega). Conceitos (timers de negócio, janela deslizante) foram reescritos do zero.

```
Copyright (c) 2026 Sri Desiyan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Dependências em tempo de execução (não incluídas no repositório)

| Pacote | Licença | Observação |
|---|---|---|
| Ultralytics (código e pesos YOLO) | **AGPL-3.0** | Extra opcional `[vision]`. Uso comercial via rede exige abrir o código ou licença comercial da Ultralytics. |
| lap | BSD-2-Clause | Associação do ByteTrack |
| PyTorch | BSD-3-Clause | |
| OpenCV (opencv-python) | Apache-2.0 | |
| FastAPI / Starlette / Uvicorn / Pydantic | MIT / BSD-3-Clause | |
| NumPy, PyYAML, psutil | BSD / MIT / BSD-3-Clause | |

Pesos treinados no COCO: anotações CC BY 4.0, imagens com licenças variadas do Flickr. Confirme os termos antes de uso comercial.
