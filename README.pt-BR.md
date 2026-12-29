# Hands-on | Criando servidores MCP com Amazon Bedrock, AWS Lambda e Amazon ECS
[English](README.md) · **StockPilot** · AIP-C01 · Skill 2.1.7

Uma das primeiras decisões ao criar um assistente de IA é como conectá-lo aos sistemas que a empresa já usa. Pense em uma loja. O catálogo traz as características de cada produto, o sistema de estoque informa quantas unidades estão disponíveis e o histórico de vendas ajuda a estimar a demanda. Como fazer o assistente descobrir o que pode consultar em cada sistema e de quais informações precisa para fazer uma consulta?

É aí que entra o **Model Context Protocol (MCP)**. Ele é um protocolo aberto que define uma forma padrão de conectar aplicações de IA a ferramentas e fontes de dados externas. Na prática, isso permite que a aplicação use o mesmo procedimento para descobrir e chamar ferramentas de sistemas diferentes, mesmo que cada sistema tenha sua própria API.

Mas o que é uma **ferramenta** nesse contexto? É uma operação que a aplicação pode solicitar, como consultar o estoque de um produto. Um **servidor MCP** disponibiliza essa operação e descreve como usá-la. Por exemplo, ele pode informar que a ferramenta `check_inventory` recebe o código do produto (`sku`) e devolve a quantidade disponível.

O **cliente MCP** é a parte da aplicação que conversa com esse servidor. Neste laboratório, a aplicação apresenta as ferramentas ao modelo pelo Amazon Bedrock. Quando o modelo sugere uma chamada, a aplicação confere os argumentos e usa o cliente MCP para executá-la. Quem acessa o banco de dados é o servidor.

## O caso de uso

Na nossa loja fictícia, a equipe de planejamento tem uma dúvida para o **StockPilot**, o assistente que vamos usar neste laboratório. **O estoque do teclado de viagem K42 vai durar mais sete dias?**

Saber quantos teclados há na loja resolve só metade do problema. Também precisamos estimar quantos serão vendidos nos próximos sete dias. Para isso, vamos criar dois servidores MCP na AWS. Um deles vai consultar o estoque atual com o AWS Lambda. O outro vai rodar no Amazon ECS com AWS Fargate e usar as vendas dos últimos sete dias como estimativa para os próximos sete.

Vamos testar também os limites de acesso. Um vendedor pode consultar os dois números, mas só a equipe de planejamento pode gerar o relatório de reposição. Nenhum dos dois perfis pode fazer compras pelo StockPilot.

Quando os resultados aparecerem, tente calcular o saldo do K42 antes de ler a resposta do modelo. Depois vamos repetir o teste com um mouse para entender por que vale a pena deixar essa conta no código.

## Dois caminhos para consultar o mesmo estoque

![Caminhos de consulta ao estoque](architecture/architecture-pt.png)

1. O CloudShell envia à API HTTP a solicitação do usuário autenticado.
2. O API Gateway valida o JWT e invoca a função Lambda.
3. Em `/lambda`, a função lê o SKU diretamente no DynamoDB.
4. Em `/ecs`, a mesma função encaminha a chamada para um balanceador interno com destino fixo.
5. O ALB recebe HTTP da Lambda na porta 80 e encaminha para a porta 8080 da tarefa no Fargate.
6. O contêiner lê o histórico. Para simplificar, a demanda da próxima semana equivale à soma das vendas dos últimos sete dias.

```mermaid
flowchart LR
  Cognito -->|JWT| CloudShell
  CloudShell <-->|Converse| Bedrock
  CloudShell -->|MCP| API[API Gateway] --> Lambda
  Lambda -->|/lambda| DynamoDB
  Lambda -->|/ecs| ALB --> Fargate --> DynamoDB
```

## Antes de começar

- [ ] Use uma conta de testes na região **US East (N. Virginia)**, `us-east-1`. Reserve cerca de 45 minutos mais a limpeza. Você pode começar do zero, sem CLI local.
- [ ] Confira o acesso ao CloudShell, S3, CloudFormation, criação e passagem de funções IAM, VPC, ELB, ECS, Lambda, API Gateway, Cognito, DynamoDB, CloudWatch Logs e X-Ray. Verifique a cota para uma VPC, um ALB e uma tarefa Fargate.
- [ ] Em Bedrock → Model catalog, confira o Amazon Nova Micro. A identidade do CloudShell precisa de `bedrock:InvokeModel` e `bedrock:InvokeModelWithResponseStream`. Use apenas dados fictícios.

**Custo estimado.** Para uma execução curta com os dados do exemplo, reserve menos de US$ 1. A tarefa Linux de 0,25 vCPU e 0,5 GB, o ALB interno e um IPv4 público somam cerca de US$ 0,04 por hora, mais unidades de capacidade, inferência, logs e requisições. Fechar o navegador mantém a cobrança da tarefa e do ALB. Se parar no meio, vá direto à limpeza.

## Passo a passo

### 1. Prepare o modelo no CloudShell

#### Conhecendo a estrutura do projeto

📂 **hands-on-bedrock-mcp-servers/**<br>
├─ 📄 [`stockpilot.json`](stockpilot.json) — template de implantação<br>
├─ 📄 [`code/server.py`](code/server.py) — implementação das ferramentas MCP<br>
└─ 📄 [`lab.py`](lab.py) — executa o cliente

☁️ **O que será criado** · `aws s3 mb` — O S3 recebe o template. O CloudFormation cria o Cognito para login, uma API HTTP, Lambda para chamadas diretas, um balanceador para o ECS no Fargate e o DynamoDB para estoque.

Abra o [CloudShell](https://console.aws.amazon.com/cloudshell/home?region=us-east-1) na barra do console. Mantenha o mesmo terminal aberto. O segundo comando mostra apenas o tamanho do ID da conta para validar a sessão com privacidade.

```bash
export AWS_DEFAULT_REGION=us-east-1
aws sts get-caller-identity --query 'length(Account)'
aws --version
python3 -V
```

![O CloudShell retorna 12 para o tamanho do ID da conta.](images/infra-create-00.png)

*O CloudShell retorna 12 para o tamanho do ID da conta.*

Gere nomes exclusivos e anote os dois valores para a limpeza. Clone o repositório e entre na pasta criada.

```bash
export STACK=stockpilot-$(openssl rand -hex 3)
export BUCKET=$STACK-$(openssl rand -hex 6)
echo "$STACK $BUCKET"
git clone --depth 1 https://github.com/higorbarbosa/hands-on-bedrock-mcp-servers.git "$STACK"
cd "$STACK"
```

#### Confira a pasta local

Você está na pasta que recebeu o nome da futura stack. Até aqui, você só baixou arquivos. Rode o comando abaixo e mantenha essa pasta como diretório de trabalho até o fim do lab.

```bash
pwd
ls -1
ls -1 code sample
```

Procure três partes. O template descreve o que vai rodar na AWS, o cliente Python conduz o experimento no CloudShell e o arquivo HTML permite explorar os resultados no seu computador.

[stockpilot.json](stockpilot.json) — É o template do CloudFormation que você vai enviar ao S3. O código dos servidores já está embutido. Basta enviar esse arquivo.

[code/server.py](code/server.py) e [code/build.py](code/build.py) — O primeiro implementa os dois servidores. O segundo inclui esse código na função Lambda e na definição de tarefa do ECS. Só rode `python3 code/build.py` se alterar o servidor ou a infraestrutura antes da implantação.

[lab.py](lab.py) — É por aqui que você começa os testes no CloudShell. O script lê as saídas da stack, autentica os usuários de teste e executa os comandos das próximas etapas. O comando seed inicia um novo arquivo local results.json. Os demais acrescentam os resultados.

[code/verify_sdk.py](code/verify_sdk.py) e [code/validate.py](code/validate.py) — O primeiro faz chamadas reais com o SDK oficial do MCP. O segundo confere os dados salvos localmente. Experimente rodar `python3 code/validate.py` agora. Sem argumentos, ele lê a execução de exemplo e deve indicar que faltam 13 teclados.

[report.py](report.py) combina a interface [code/view.html](code/view.html) com os dados de uma execução real em [sample/run.json](sample/run.json). Para substituir o painel [report.html](report.html) pelo seu, passe results.json ao report.py depois dos testes.

As pastas architecture e images guardam as ilustrações do guia. Se o lab.py não aparecer, confira o caminho exibido por pwd e volte à raiz do repositório antes de continuar.

#### O que o CloudFormation vai criar na AWS?

Acompanhe uma consulta ao K42. O Cognito emite o token de acesso e a API HTTP o valida nas duas rotas POST. A mesma função Lambda recebe as duas chamadas. Em /lambda, ela consulta o catálogo com dynamodb:GetItem. Em /ecs, encaminha a solicitação a um balanceador interno que atende uma tarefa no Fargate. A função IAM da tarefa também permite dynamodb:PutItem para gravar relatórios.

A stack inclui uma VPC, duas sub-redes, grupos de segurança, um endpoint de gateway para o DynamoDB e grupos de logs. A Lambda usa rastreamento ativo do X-Ray. O bucket temporário fica fora da stack. A identidade do CloudShell invoca o Bedrock diretamente, sem provisionar um endpoint de modelo. O ALB e a tarefa começam a gerar custos durante a implantação.

#### Como funcionam os servidores MCP?

Abra a [função rpc em server.py](code/server.py#L45-L76). Os trechos a seguir são para leitura. Primeiro o cliente envia initialize. Os dois servidores devolvem a versão do protocolo e informam que oferecem ferramentas. Como listChanged vale false, o cliente precisa pedir uma nova lista quando o catálogo mudar.

```python
if method=="initialize":
    return reply(dict(protocolVersion=VERSION,capabilities={"tools":{"listChanged":False}},
                      serverInfo={"name":"stockpilot-"+backend,"version":"1.0"}))
```

Em tools/list, o servidor escolhe o catálogo conforme o destino e filtra as operações pela permissão do usuário. Observe o que acontece com as ferramentas de relatório quando o usuário é um vendedor.

```python
if not manager:
    for n in ["generate_restock_report","get_job_status"]:tools.pop(n,None)
if method=="tools/list":return reply({"tools":[spec(k,v) for k,v in tools.items()]})
```

Quando chega tools/call, o servidor volta a conferir se o nome está entre as ferramentas permitidas, valida os argumentos e só então executa a operação. Imagine uma chamada a check_inventory sem sku. Ela para antes da consulta ao banco.

```python
if method!="tools/call":return reply({"code":-32601,"message":"Method not found"},True)
name=params.get("name")
args=params.get("arguments",{})
if not isinstance(name,str) or name not in tools:
    return reply({"code":-32602,"message":"Unknown or unauthorized tool"},True)
key=spec(name,"")["inputSchema"]["required"][0]
if not isinstance(args,dict) or set(args)!={key} or not isinstance(args[key],str) or not 1<=len(args[key])<=64:
    return reply({"code":-32602,"message":"Expected one "+key},True)
value=call(name,args,manager)
```

#### Como o Amazon Bedrock usa uma ferramenta?

No [comando chat](lab.py#L112-L130), o cliente adapta o nome, a descrição e o esquema de entrada do MCP ao formato toolSpec do Bedrock. Ele oferece uma ferramenta por chamada Converse. Para o K42, consulta primeiro o estoque e depois a demanda.

```python
tool=dict(name=name,description=spec['description'],inputSchema={'json':spec['inputSchema']})
response=br.converse(modelId='amazon.nova-micro-v1:0',messages=messages,
  toolConfig=dict(tools=[dict(toolSpec=tool)],toolChoice={'any':{}}),inferenceConfig=dict(maxTokens=120,temperature=0))
```

O Nova Micro propõe um toolUse. O cliente confere o nome e o SKU antes de enviar tools/call. Os asserts abaixo são verificações do lab. Em produção, valide a entrada com tratamento explícito de erros mesmo quando as otimizações do Python estiverem ativas.

```python
msg=response['output']['message']
use=next(block['toolUse'] for block in msg['content'] if 'toolUse' in block)
assert use['name']==name and use['input']=={'sku':sku},use
data=call(h,name,use['input'])[0]
```

A aplicação reúne os dois números em um novo prompt para o ConverseStream. Depois você vai comparar a frase gerada com o saldo calculado em código. Antes disso, valide o template. A validação confere a estrutura e informa as capacidades necessárias sem criar recursos.

```bash
aws cloudformation validate-template --template-body file://stockpilot.json --query '[Description,Capabilities]'
```

![CAPABILITY_IAM indica que precisamos revisar as funções de execução.](images/infra-create-02.png)

*CAPABILITY_IAM indica que precisamos revisar as funções de execução.*

Crie um bucket temporário privado e envie apenas o modelo. Mantenha o bloqueio de acesso público ativo. Copie a URL da última linha.

```bash
aws s3 mb "s3://$BUCKET" && aws s3 cp stockpilot.json "s3://$BUCKET/"
echo "https://$BUCKET.s3.us-east-1.amazonaws.com/stockpilot.json"
```

![O bucket fica fora da stack. Vamos removê-lo separadamente.](images/infra-create-03.png)

*O bucket fica fora da stack. Vamos removê-lo separadamente.*

### 2. Implante pelo CloudFormation

Abra **CloudFormation → Stacks → Create stack → With new resources**. Selecione **Choose an existing template** e **Amazon S3 URL**, cole a URL e clique em **Next**.

![Escolha a opção do S3 para usar o arquivo enviado.](images/infra-create-01.png)

*Escolha a opção do S3 para usar o arquivo enviado.*

Em **Stack name**, digite o valor exibido para `$STACK`. Preserve o prefixo em minúsculas. O cliente o confere antes de alterar os dados. Clique em **Next**.

![O modelo dispensa parâmetros adicionais.](images/infra-create-05.png)

*O modelo dispensa parâmetros adicionais.*

Se a conta permitir, deixe a função IAM opcional em branco. Mantenha **Roll back all stack resources**. Preservar recursos criados antes de uma falha pode deixar uma tarefa em execução.

![O rollback define o que acontece se a criação falhar.](images/infra-create-06.png)

*O rollback define o que acontece se a criação falhar.*

Role até **Capabilities**. Revise as permissões no [gerador](code/build.py). A Lambda consulta a tabela e o contêiner também grava relatórios. Marque a confirmação de criação de recursos IAM e avance.

![Sem essa confirmação, o CloudFormation bloqueia a implantação.](images/infra-create-07.png)

*Sem essa confirmação, o CloudFormation bloqueia a implantação.*

Confira o bucket, a região e o nome. No fim da página, clique em **Submit**.

![Confira a origem do modelo antes de enviar.](images/infra-create-08.png)

*Confira a origem do modelo antes de enviar.*

Abra **Events** e atualize. Se começar o rollback, localize o primeiro recurso com falha e leia **Status reason** antes de tentar novamente.

![CREATE_IN_PROGRESS marca o início da criação.](images/infra-create-09.png)

*CREATE_IN_PROGRESS marca o início da criação.*

Abra **Resources**. Use os IDs físicos para acessar os componentes a seguir. Deixe a aba da stack aberta para voltar a ela.

![Recursos independentes ficam disponíveis em momentos diferentes.](images/infra-create-10.png)

*Recursos independentes ficam disponíveis em momentos diferentes.*

### 3. Confira os dois caminhos de execução

Abra **ECS → Clusters → sua stack → Services**. O serviço pede ao ECS que mantenha uma tarefa. Se continuar em zero, procure erros de capacidade ou de download da imagem nos eventos do serviço.

![A implantação pode estar ativa enquanto a tarefa inicia.](images/infra-console-19.png)

*A implantação pode estar ativa enquanto a tarefa inicia.*

Em **Tasks**, procure **Running**. O IP público permite baixar a imagem sem NAT Gateway. O grupo de segurança restringe o tráfego da aplicação ao ALB.

![Running confirma a inicialização do contêiner.](images/infra-console-20.png)

*Running confirma a inicialização do contêiner.*

Em **EC2 → Target groups**, selecione o grupo da stack e abra **Targets**. Aguarde um IP saudável. Se o teste falhar, confira a porta 8080 e os logs da tarefa.

![Healthy confirma que o balanceador alcança o serviço.](images/infra-console-38.png)

*Healthy confirma que o balanceador alcança o serviço.*

Volte a **Stack info** e aguarde **CREATE_COMPLETE** antes de executar o cliente.

![A stack está pronta para os testes.](images/infra-console-25.png)

*A stack está pronta para os testes.*

Abra **Outputs**. O cliente lê os cinco valores automaticamente. Use Table, Pool e ApiUrl para localizar os recursos no console.

![LogGroup aponta para os logs da tarefa. A Lambda tem um grupo próprio.](images/infra-console-24.png)

*LogGroup aponta para os logs da tarefa. A Lambda tem um grupo próprio.*

Abra **Cognito → User pools** e selecione o pool indicado em Outputs. Compare o ID com o último trecho da URL do emissor dos tokens.

![O emissor identifica o pool que autenticou o usuário.](images/infra-console-13.png)

*O emissor identifica o pool que autenticou o usuário.*

Em **Sign-up**, vá até **Self-service sign-up**. Mantenha o cadastro desativado. O lab concede privilégios pelo nome de usuário, por isso só o administrador deve criar essas identidades.

![Se qualquer pessoa pudesse registrar o nome planner, a autorização perderia o sentido.](images/infra-console-14.png)

*Se qualquer pessoa pudesse registrar o nome planner, a autorização perderia o sentido.*

Em **API Gateway → APIs**, abra a API HTTP e localize o estágio padrão. A URL já inclui tudo que vem antes da rota.

![Use o endpoint da API desta região.](images/infra-console-26.png)

*Use o endpoint da API desta região.*

Abra **Routes** e expanda os dois caminhos. Ambos aceitam POST e invocam a mesma função Lambda.

![O caminho seleciona o servidor MCP.](images/infra-console-30.png)

*O caminho seleciona o servidor MCP.*

Em **Authorization → Manage authorizers**, confira o emissor e o público esperado. Compare com o pool e o ClientId de Outputs. Confira a associação nas duas rotas.

![O autorizador JWT verifica o token antes de executar a Lambda.](images/infra-console-31.png)

*O autorizador JWT verifica o token antes de executar a Lambda.*

Por fim, em **DynamoDB → Tables**, selecione a tabela de Outputs. Confira se está ativa. Vamos usar prefixos para separar produtos, pedidos e relatórios na mesma tabela.

![A chave de partição pk identifica cada item.](images/infra-console-15.png)

*A chave de partição pk identifica cada item.*

### 4. Descubra as ferramentas e atualize o catálogo

![Descoberta MCP e uso das ferramentas pelo Bedrock](architecture/tools-pt.png)

1. O cliente inicializa cada servidor e solicita o catálogo.
2. O gateway encaminha a solicitação autenticada à Lambda.
3. A Lambda verifica no DynamoDB se a consulta de fornecedor está habilitada.
4. Mais adiante, o cliente converte o esquema MCP escolhido em um `toolSpec` do Bedrock.
5. O Nova Micro sugere um `toolUse`. O cliente confere o nome e o SKU.
6. O cliente envia `tools/call` à rota que ofereceu a ferramenta.

De volta ao CloudShell, execute na ordem abaixo. **seed reinicia o results.json** e remove a configuração de fornecedor. O segundo comando cria o usuário temporário planner, lista os dois catálogos, ativa a consulta de fornecedor e repete a listagem. Use um pool exclusivo, pois o script redefine as senhas de teste a cada login.

```bash
python3 lab.py "$STACK" seed
python3 lab.py "$STACK" discover
```

![A Lambda passa de quatro para cinco ferramentas. O pedido A17 já foi enviado.](images/infra-verify-27.png)

*A Lambda passa de quatro para cinco ferramentas. O pedido A17 já foi enviado.*

### 5. Teste o acesso e acompanhe um relatório

![Permissões e ciclo de vida do relatório](architecture/jobs-pt.png)

1. O Cognito emite tokens de acesso para duas identidades de teste.
2. O CloudShell inclui o token Bearer na solicitação.
3. A Lambda lê os dados validados do token e determina o acesso de planejamento. Só um indicador de permissão segue para o serviço privado.
4. O ALB encaminha a chamada. O contêiner confere novamente a permissão da ferramenta.
5. O Fargate registra o trabalho pendente e uma thread em segundo plano grava o resultado.
6. Na consulta de status, o DynamoDB devolve ao contêiner o item salvo.

Execute os testes de acesso. Quais chamadas chegam ao servidor? O script tenta inclusive chamar diretamente uma ferramenta oculta para o viewer.

```bash
python3 lab.py "$STACK" security
```

![Tokens ausentes ou inválidos geram 401. O viewer autenticado recebe um erro JSON-RPC dentro de HTTP 200.](images/infra-verify-28.png)

*Tokens ausentes ou inválidos geram 401. O viewer autenticado recebe um erro JSON-RPC dentro de HTTP 200.*

Em **Cognito → Users**, confira os dois usuários. Ambos conseguem entrar. O servidor decide quais ações cada um pode executar.

![Os dois usuários estão habilitados e têm permissões diferentes.](images/infra-console-42.png)

*Os dois usuários estão habilitados e têm permissões diferentes.*

Em **DynamoDB → Explore items**, selecione a tabela do lab e clique em **Scan → Run**. Localize a chave que começa com JOB#. A varredura é pequena aqui. Na aplicação real, consulte a chave conhecida diretamente.

![O trabalho chegou a DONE. Na mesma tabela estão os dois produtos, o pedido e a configuração do fornecedor.](images/infra-verify-37.png)

*O trabalho chegou a DONE. Na mesma tabela estão os dois produtos, o pedido e a configuração do fornecedor.*

### 6. Consulte o Amazon Bedrock sobre os dois produtos

Execute as duas consultas. Para cada SKU, a aplicação oferece uma ferramenta por chamada Converse e exige uma solicitação de uso. Depois envia os dois resultados em um novo prompt pelo ConverseStream. A identidade IAM do CloudShell acessa o Bedrock. O token do Cognito serve para a API HTTP.

```bash
python3 lab.py "$STACK" chat
```

![Leia os dois resultados antes de confiar na frase gerada.](images/infra-verify-29.png)

*Leia os dois resultados antes de confiar na frase gerada.*

**Percebeu a inversão?** Na nossa execução, o modelo disse que sobrariam 13 teclados. Oito em estoque menos 21 vendas previstas dão **−13**. O relatório recomendou corretamente a reposição de 13 unidades. O primeiro trecho chegou em 235 ms para K42 e 244 ms para M10, contando apenas a geração final. Os tempos e o texto podem variar.

### 7. Meça os dois caminhos

Execute quatro lotes de 18 consultas de estoque. Mantemos SKU, identidade e tabela e variamos o caminho e a concorrência do cliente. A descoberta já aqueceu os endpoints.

```bash
python3 lab.py "$STACK" benchmark
```

![Cada linha mostra média e p95 em milissegundos e requisições por segundo.](images/infra-verify-32.png)

*Cada linha mostra média e p95 em milissegundos e requisições por segundo.*

Confirme os dois servidores com o SDK oficial do MCP para Python. O ambiente virtual isola as dependências da AWS CLI. Se o Python padrão for antigo, crie o ambiente com Python 3.11 ou superior.

```bash
python3 -m venv .venv
.venv/bin/pip install -q 'mcp==1.30.0' boto3
.venv/bin/python code/verify_sdk.py "$STACK"
```

![Os dois clientes negociaram a versão 2025-06-18 e leram oito unidades do K42.](images/infra-verify-40.png)

*Os dois clientes negociaram a versão 2025-06-18 e leram oito unidades do K42.*

### 8. Investigue uma chamada

Abra **CloudWatch → Log groups → /aws/lambda/sua-stack**. Pesquise `check_inventory` nos fluxos. O filtro equivalente no CloudShell está abaixo. Depois compare o id JSON-RPC com a requisição em Execution Trace.

```bash
aws logs filter-log-events --log-group-name "/aws/lambda/$STACK" \
  --filter-pattern 'check_inventory' --max-items 5 --query 'events[].message' --output text
```

![O log relaciona o ID da solicitação ao servidor, à ferramenta e ao resultado da busca.](images/infra-verify-35.png)

*O log relaciona o ID da solicitação ao servidor, à ferramenta e ao resultado da busca.*

Procure rastros amostrados da Lambda nos últimos 15 minutos. A entrega pode levar alguns minutos. O ID do X-Ray identifica um rastreamento da AWS. Já o id JSON-RPC liga uma pergunta à resposta.

```bash
aws xray get-trace-summaries --start-time $(date -u -d '15 minutes ago' +%s) \
  --end-time $(date -u +%s) --filter-expression "service(\"$STACK\")" \
  --query 'TraceSummaries[:5].[Id,Duration,HasError]' --output table
```

![As durações cobrem a atividade amostrada da Lambda. O contêiner não tem instrumentação do X-Ray.](images/infra-verify-36.png)

*As durações cobrem a atividade amostrada da Lambda. O contêiner não tem instrumentação do X-Ray.*

Valide os cálculos, gere a aplicação local e procure o tempo de inicialização da Lambda. Uma linha com Init Duration, sozinha, não identifica qual chamada ficou lenta.

```bash
python3 code/validate.py results.json
python3 report.py results.json
aws logs filter-log-events --log-group-name "/aws/lambda/$STACK" \
  --filter-pattern '"Init Duration"' --query 'events[:3].message' --output text
```

![O validador confere o relatório, a negativa de acesso e as amostras. A inicialização levou cerca de meio segundo.](images/infra-verify-41.png)

*O validador confere o relatório, a negativa de acesso e as amostras. A inicialização levou cerca de meio segundo.*

### 9. Explore sua execução no StockPilot

Em **CloudShell → Actions → Download file**, cole o caminho completo de `report.html` exibido no terminal, baixe o arquivo e abra no navegador. A aplicação reproduz localmente as respostas da sua execução. Navegar pelas telas não gera cobranças. Para explorar nossa execução offline, baixe [report.html](report.html) pelo botão **Download raw file** do GitHub ou rode `python3 report.py` na raiz do repositório.

Em **Chat**, selecione **K42**. Compare Verified balance com Raw model output. Mesmo com uma chamada válida, a recomendação de negócio pode sair errada.

![O saldo calculado mostra que faltam 13 teclados.](images/app-a1.png)

*O saldo calculado mostra que faltam 13 teclados.*

Escolha **M10**. A loja tem 32 mouses e espera vender dez. Quantos precisa comprar?

![Com sobra de 22 unidades, a reposição é zero.](images/app-a2.png)

*Com sobra de 22 unidades, a reposição é zero.*

Abra **Tool Explorer → Initial discovery**. Localize check_inventory nos dois lados. A aplicação precisa guardar o nome do servidor para distinguir ferramentas homônimas.

![O planner começou com quatro ferramentas na Lambda e cinco no Fargate.](images/app-a3.png)

*O planner começou com quatro ferramentas na Lambda e cinco no Fargate.*

Selecione **After refresh**. Procure get_supplier. Como os servidores anunciam `listChanged: false`, o cliente repete tools/list explicitamente após alterar a configuração.

![A nova ferramenta aparece sem uma nova implantação da Lambda.](images/app-a4.png)

*A nova ferramenta aparece sem uma nova implantação da Lambda.*

Escolha **Input schemas**. Leia required e additionalProperties. A consulta de fornecedor exige o código do produto. A de status exige o identificador do trabalho.

![Os dois campos são strings, mas sku e job têm funções distintas.](images/app-a5.png)

*Os dois campos são strings, mas sku e job têm funções distintas.*

Abra **Execution Trace → Initialize**. Compare as versões do protocolo. Em **Notification**, observe a confirmação sem resultado JSON-RPC. O lab implementa um subconjunto do Streamable HTTP com JSON, sem sessões nem SSE.

![A inicialização define a versão do protocolo e os recursos disponíveis.](images/app-a6.png)

*A inicialização define a versão do protocolo e os recursos disponíveis.*

Selecione **Inventory**. Confira se a resposta carrega o mesmo id da solicitação. O texto em content contém o resultado serializado da ferramenta.

![A Lambda devolve o estoque atual do K42.](images/app-a7.png)

*A Lambda devolve o estoque atual do K42.*

Agora selecione **Forecast**. O SKU continua igual, mas a ferramenta e o servidor mudam. O contêiner calcula a estimativa de sete dias.

![O Fargate devolve uma demanda prevista de 21 unidades.](images/app-a8.png)

*O Fargate devolve uma demanda prevista de 21 unidades.*

Escolha **Invalid input**. Compare o objeto vazio de argumentos com o SKU obrigatório. Corrija a entrada antes de tentar novamente.

![O servidor rejeita a ausência do campo com o código −32602.](images/app-a9.png)

*O servidor rejeita a ausência do campo com o código −32602.*

Em **Security**, compare Viewer e Planner. Esta implementação usa o mesmo código para argumentos inválidos e ferramentas indisponíveis. Confira a identidade e a mensagem para distinguir as causas.

![O status HTTP sozinho não confirma a execução da ferramenta.](images/app-a10.png)

*O status HTTP sozinho não confirma a execução da ferramenta.*

Abra **Report jobs**. Compare o ID com o sufixo após JOB#. A thread pode terminar antes da primeira consulta. Se a tarefa parar durante o cálculo, o item pode ficar pendente. Para processamento durável, use uma fila e um consumidor idempotente.

![O relatório sugere 13 unidades sem emitir um pedido de compra.](images/app-a11.png)

*O relatório sugere 13 unidades sem emitir um pedido de compra.*

Abra **Performance** e compare um e três clientes concorrentes. Com três, medimos 21,82 requisições/s pela Lambda e 28,85 pelo caminho do contêiner. Este também passa pela Lambda e pelo ALB. Com 18 amostras, o p95 pelo método de posto mais próximo é o máximo. Repita com mais observações antes de escolher a infraestrutura.

![Compare os caminhos completos sob a mesma carga.](images/app-a12.png)

*Compare os caminhos completos sob a mesma carga.*

### 10. Remova os recursos

Depois de baixar o relatório, abra **CloudFormation → Stacks**, selecione apenas a stack criada, clique em **Delete** e confirme a exclusão normal. Mantenha as funções de execução até liberar as interfaces de rede.

![A exclusão ocorre em etapas. Aguarde DELETE_COMPLETE na própria stack.](images/infra-cleanup-44.png)

*A exclusão ocorre em etapas. Aguarde DELETE_COMPLETE na própria stack.*

Em **S3 → Buckets**, abra o bucket temporário, selecione stockpilot.json e exclua esse objeto. Volte a Buckets e exclua o bucket vazio confirmando o nome. Confira os dois resultados no mesmo terminal. Espere DELETE_COMPLETE e zero. Se a exclusão falhar, abra Events e resolva a dependência indicada antes de repetir.

```bash
echo "$STACK $BUCKET"
aws cloudformation list-stacks --query "StackSummaries[?StackName=='$STACK'].[StackName,StackStatus]" --output table
aws s3api list-buckets --query "length(Buckets[?Name=='$BUCKET'])"
```

## Dicas para o exame · AIP-C01

- **Descoberta** informa o que está disponível. Confira a autorização a cada chamada. Esconder o botão não impede o acesso direto.
- **Streaming** entrega texto aos poucos. Um ID de trabalho permite buscar o resultado depois. O StockPilot usa os dois padrões para necessidades diferentes.
- **Amazon Bedrock AgentCore Gateway** é uma opção para centralizar ferramentas em um ponto de acesso MCP gerenciado. Aqui implementamos protocolo, roteamento e validação. O API Gateway cuida do HTTP e da validação do JWT.

## Resumo

Usamos dois servidores MCP para responder a uma dúvida de estoque. O teste mais importante veio depois que as chamadas funcionaram. Conferir o sinal de um número mudou a recomendação de uma sobra de teclados para a necessidade de repor 13 unidades.

[Code](code/README.md) · [MCP](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) · [Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/tool-use.html) · [AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html) · [Fargate](https://aws.amazon.com/fargate/pricing/) · [ELB](https://aws.amazon.com/elasticloadbalancing/pricing/) · [IPv4](https://aws.amazon.com/vpc/pricing/)
