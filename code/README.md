# StockPilot · Implementation / Implementação

| File | English | Português |
|---|---|---|
| [server.py](server.py) | MCP dispatcher, Lambda handler and HTTP container | Implementação MCP, função Lambda e servidor HTTP do contêiner |
| [build.py](build.py) | Run `python3 code/build.py` from the root after editing server.py to regenerate the deployment template. | Após editar server.py, rode `python3 code/build.py` na raiz para atualizar o modelo de implantação. |
| [lab.py](../lab.py) | CloudShell host, authentication, discovery, inference and timing | Cliente no CloudShell, autenticação, descoberta, inferência e medição |
| [verify_sdk.py](verify_sdk.py) | Independent SDK check of both routes | Teste das duas rotas pelo SDK |
| [validate.py](validate.py) | Offline checks on recorded data | Verificação local dos dados gravados |
| [report.py](../report.py) · [view.html](view.html) | Render the interactive report from [sample data](../sample/run.json) or your results.json | Gere o relatório interativo com os dados de exemplo ou seu results.json |

[Walkthrough](../README.md) · [Passo a passo](../README.pt-BR.md)
