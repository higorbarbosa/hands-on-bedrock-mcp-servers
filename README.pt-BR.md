# Hands-on | Criando servidores MCP com Amazon Bedrock, AWS Lambda e Amazon ECS
[English](README.md) · **StockPilot** · AIP-C01 · Skill 2.1.7

Pense na última vez que você perguntou a uma loja se havia um produto disponível. Para responder, o atendente provavelmente consultou o estoque. Se você fizesse a mesma pergunta a um assistente de IA, de onde viria a resposta?

É aí que entra o **Model Context Protocol (MCP)**, um protocolo aberto que permite conectar aplicações de IA a ferramentas e fontes de dados. Ele define como uma aplicação descobre quais operações um sistema oferece, quais dados precisa enviar e como pedir que o sistema execute cada operação.

Vamos traduzir isso para o exemplo da loja. Consultar o estoque é uma **ferramenta**. O **servidor MCP** que oferece essa ferramenta informa que ela se chama `check_inventory` e precisa de um código de produto, o `sku`. Com essas informações, o **cliente MCP**, que faz parte do assistente, já sabe como pedir a consulta.

E onde entra o modelo? Neste laboratório, o assistente apresenta a ferramenta ao modelo pelo Amazon Bedrock. Se o modelo sugerir uma consulta, o assistente confere os argumentos e encaminha o pedido pelo cliente MCP. Assim, o modelo pode usar a informação de estoque sem receber credenciais do banco de dados.

## O caso de uso do StockPilot

Na nossa loja fictícia, a equipe de planejamento precisa decidir se já é hora de repor um produto. A pergunta que ela faz ao **StockPilot**, o assistente da loja, é bem direta.

> Temos teclados de viagem K42 suficientes para os próximos sete dias?

Para responder, vamos combinar duas informações. Um servidor MCP no AWS Lambda consulta quantos teclados temos hoje. O outro, executado no Amazon ECS com AWS Fargate, calcula quantas unidades vendemos nos últimos sete dias. Para simplificar, vamos assumir que o ritmo de vendas continuará o mesmo.

Tanto o vendedor (`viewer`) quanto o responsável pelo planejamento (`planner`) podem consultar esses números. Só o segundo pode gerar um relatório de reposição. A decisão de comprar continua com a equipe.

Quando os números aparecerem, faça a conta antes de ler a resposta do modelo. Vale a pena guardar o resultado para comparar com o relatório.

## Dois caminhos para consultar o mesmo estoque

![Caminhos de consulta ao estoque](architecture/architecture-pt.png)

1. **De onde parte a consulta?** No CloudShell, o cliente envia o código do produto e o token de acesso do usuário à API HTTP.
2. **Quem pode entrar?** O API Gateway valida o token JWT emitido pelo Amazon Cognito antes de chamar a função Lambda.
3. **Quantas unidades temos?** Pela rota `/lambda`, a própria função busca o produto no DynamoDB e devolve o estoque atual.
4. **E se precisarmos do histórico?** Pela rota `/ecs`, a mesma função encaminha a chamada a um Application Load Balancer (ALB) interno.
5. O ALB recebe a chamada na porta 80 e a entrega ao contêiner na porta 8080. É ali que roda o segundo servidor MCP.
6. Com o histórico do DynamoDB em mãos, o contêiner soma as vendas da semana e devolve a estimativa de demanda.

```mermaid
flowchart LR
  Cognito -->|JWT| CloudShell
  CloudShell <-->|Converse| Bedrock
  CloudShell -->|MCP| API[API Gateway] --> Lambda
  Lambda -->|/lambda| DynamoDB
  Lambda -->|/ecs| ALB --> Fargate --> DynamoDB
```

## Antes de começar

Reserve cerca de 45 minutos para o exercício e mais alguns minutos para a limpeza. Vamos usar o CloudShell, então você pode acompanhar tudo pelo navegador.

- [ ] Entre em uma conta de testes e selecione **US East (N. Virginia)** (`us-east-1`). Use apenas dados fictícios.
- [ ] Confirme que você pode usar o CloudShell, criar um bucket S3 e implantar uma stack pelo CloudFormation. A implantação exige permissões para criar e passar funções IAM e gerenciar recursos de VPC, ELB, ECS, Lambda, API Gateway, Cognito, DynamoDB, CloudWatch Logs e X-Ray.
- [ ] Confira se há cota disponível para uma VPC, um ALB e uma tarefa do Fargate.
- [ ] Localize o **Amazon Nova Micro** em **Amazon Bedrock → Model catalog**. Para testar as duas formas de resposta, a identidade que você usa no CloudShell precisa das permissões `bedrock:InvokeModel` e `bedrock:InvokeModelWithResponseStream`.

**Quanto custa?** A estimativa para uma execução curta com os dados do exemplo é de menos de US$ 1. A tarefa Linux de 0,25 vCPU e 0,5 GB, o ALB interno e um IPv4 público somam cerca de US$ 0,04 por hora. Acrescente a esse valor o consumo de capacidade do ALB, as chamadas ao modelo, os logs e as requisições.

Se precisar interromper o exercício, siga a [etapa de limpeza](#10-remova-os-recursos). Fechar o navegador deixa a tarefa e o balanceador em execução, gerando custos.

## Passo a passo

### 1. Prepare o projeto no CloudShell

#### Conhecendo a estrutura do projeto

Antes de baixar o projeto, vale saber onde procurar cada coisa. Para reproduzir o laboratório, você pode usar os arquivos como estão.

📂 **hands-on-bedrock-mcp-servers/**<br>
├─ 📄 [`stockpilot.json`](stockpilot.json) — é o template que vamos entregar ao CloudFormation. Ele já inclui o código dos dois servidores.<br>
├─ 📄 [`code/server.py`](code/server.py) — aqui você pode ver como cada ferramenta consulta o estoque ou calcula a demanda.<br>
├─ 📄 [`lab.py`](lab.py) — é o cliente que vamos executar no CloudShell para entrar com os dois perfis e testar as ferramentas.<br>
└─ 📄 [`report.py`](report.py) — transforma os resultados dos testes em um painel que você pode abrir no navegador.

#### ☁️ O que vamos criar na AWS?

Você pode reproduzir toda a arquitetura do diagrama a partir de um único arquivo, o `stockpilot.json`. Vamos guardá-lo em um bucket temporário do Amazon S3 e informar a URL do arquivo ao CloudFormation. A partir daí, o CloudFormation cria e gerencia os recursos em conjunto, em uma *stack*.

Para entender o papel de cada recurso, pense nas três perguntas que o StockPilot precisa responder.

- **Quem está fazendo o pedido?** O Cognito identifica o usuário, e o API Gateway verifica o token antes de aceitar a consulta.
- **Quem vai responder?** A função Lambda resolve a consulta de estoque. Para a previsão de vendas, ela encaminha o pedido por um balanceador interno ao serviço do ECS no Fargate.
- **De onde vêm os números?** Os dois servidores leem a mesma tabela do DynamoDB, onde também vamos guardar os relatórios de reposição.

A stack inclui a rede, as permissões e os logs. Já o bucket fica fora dela. Guarde esse detalhe para a hora da limpeza.

#### Confira a sessão e baixe o projeto

Abra o [CloudShell](https://console.aws.amazon.com/cloudshell/home?region=us-east-1) pela barra superior do console. Vamos usar a mesma sessão até o fim para manter os nomes dos recursos disponíveis. O comando do STS abaixo mostra quantos dígitos tem o ID da conta, sem expor o número.

```bash
export AWS_DEFAULT_REGION=us-east-1
aws sts get-caller-identity --query 'length(Account)'
aws --version
python3 -V
```

![O CloudShell retorna 12 para o tamanho do ID da conta.](images/infra-create-00.png)

*O resultado esperado é 12. Ele confirma que a sessão respondeu, mas não identifica qual conta está em uso.*

Os próximos comandos geram dois nomes exclusivos. Anote os valores de `STACK` e `BUCKET`, pois vamos precisar deles na limpeza. O Git vai usar o nome da stack também como nome da pasta local.

```bash
export STACK=stockpilot-$(openssl rand -hex 3)
export BUCKET=$STACK-$(openssl rand -hex 6)
echo "$STACK $BUCKET"
git clone --depth 1 https://github.com/higorbarbosa/hands-on-bedrock-mcp-servers.git "$STACK"
cd "$STACK"
```

#### Confira a pasta local

Até aqui, nenhum recurso foi criado na AWS. Confira se você está na raiz do projeto antes de executar os scripts.

```bash
pwd
ls -1
ls -1 code sample
```

O caminho exibido por `pwd` deve terminar com o valor de `$STACK`. Se `lab.py` e `stockpilot.json` não aparecerem juntos na listagem, volte à pasta criada pelo Git.

Quer conferir o funcionamento antes de gastar com a implantação? Rode `python3 code/validate.py`. Sem argumentos, o [validador](code/validate.py) usa os [dados de exemplo](sample/run.json) e deve indicar que faltam 13 teclados. Já o [teste com o SDK oficial](code/verify_sdk.py) faz chamadas reais e fica para a etapa 7.

Se você modificar o servidor ou a infraestrutura, execute `python3 code/build.py` antes de enviar o template. O [gerador](code/build.py) incorpora o código atualizado à função Lambda e à definição da tarefa do ECS.

#### Como funcionam os servidores MCP?

Antes de implantar, abra a [função `rpc` em `server.py`](code/server.py#L45-L76). Os próximos trechos já fazem parte do projeto, então basta acompanhar a leitura.

A conversa começa com `initialize`. É quando o cliente descobre qual versão do protocolo o servidor aceita e se ele oferece ferramentas. Repare em `listChanged`. Como o valor é `false`, o cliente precisa consultar o catálogo de novo para descobrir mudanças.

```python
if method=="initialize":
    return reply(dict(protocolVersion=VERSION,capabilities={"tools":{"listChanged":False}},
                      serverInfo={"name":"stockpilot-"+backend,"version":"1.0"}))
```

Agora imagine que você entrou como vendedor. Ao receber `tools/list`, o servidor seleciona o catálogo da rota e filtra o que seu perfil pode usar. Veja no código por que as ferramentas de relatório ficam de fora.

```python
if not manager:
    for n in ["generate_restock_report","get_job_status"]:tools.pop(n,None)
if method=="tools/list":return reply({"tools":[spec(k,v) for k,v in tools.items()]})
```

E se o vendedor souber o nome da ferramenta e tentar chamá-la mesmo assim? Ao receber `tools/call`, o servidor verifica a permissão de novo. Depois confere os argumentos. Uma chamada a `check_inventory` sem `sku`, por exemplo, é rejeitada antes de chegar ao DynamoDB.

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

No [comando `chat`](lab.py#L112-L130), o próprio StockPilot decide a ordem das consultas. Para o K42, começa pelo estoque e depois pede a previsão. A cada chamada a `Converse`, o cliente apresenta uma única ferramenta ao modelo, convertendo o nome, a descrição e o esquema de entrada do MCP para o formato `toolSpec` do Bedrock.

```python
tool=dict(name=name,description=spec['description'],inputSchema={'json':spec['inputSchema']})
response=br.converse(modelId='amazon.nova-micro-v1:0',messages=messages,
  toolConfig=dict(tools=[dict(toolSpec=tool)],toolChoice={'any':{}}),inferenceConfig=dict(maxTokens=120,temperature=0))
```

A resposta do Nova Micro traz um bloco `toolUse` com a chamada sugerida. Antes de enviar `tools/call`, o cliente confere se o modelo pediu a ferramenta esperada para o produto certo. Usamos `assert` para facilitar a leitura do teste. Em produção, trate os erros explicitamente, pois o Python pode desativar essas verificações quando roda com otimizações.

```python
msg=response['output']['message']
use=next(block['toolUse'] for block in msg['content'] if 'toolUse' in block)
assert use['name']==name and use['input']=={'sku':sku},use
data=call(h,name,use['input'])[0]
```

Com os dois valores, o StockPilot monta uma nova pergunta e usa `ConverseStream` para receber a resposta aos poucos. Na etapa 6, vamos conferir se a conclusão do modelo bate com os números.

#### Valide o template e envie o arquivo ao S3

Agora volte ao CloudShell. O comando abaixo verifica a estrutura do template e informa quais permissões você precisará reconhecer na implantação. Ainda dá tempo de corrigir o arquivo sem criar recursos.

```bash
aws cloudformation validate-template --template-body file://stockpilot.json --query '[Description,Capabilities]'
```

![CAPABILITY_IAM indica que precisamos revisar as funções de execução.](images/infra-create-02.png)

*CAPABILITY_IAM indica que precisamos revisar as funções de execução.*

Se a validação passou, use `aws s3 mb` para criar o bucket e `aws s3 cp` para enviar apenas o template. Mantenha o bloqueio de acesso público ativado. Copie a URL da última linha para usar no CloudFormation.

```bash
aws s3 mb "s3://$BUCKET" && aws s3 cp stockpilot.json "s3://$BUCKET/"
echo "https://$BUCKET.s3.us-east-1.amazonaws.com/stockpilot.json"
```

![O bucket fica fora da stack. Vamos removê-lo separadamente.](images/infra-create-03.png)

*O bucket fica fora da stack. Vamos removê-lo separadamente.*

### 2. Implante pelo CloudFormation

Com a URL em mãos, abra **CloudFormation → Stacks → Create stack → With new resources**. Em **Choose an existing template**, escolha **Amazon S3 URL** e cole o endereço que você acabou de copiar. Clique em **Next**.

![Escolha a opção do S3 para usar o arquivo enviado.](images/infra-create-01.png)

*Escolha a opção do S3 para usar o arquivo enviado.*

Em **Stack name**, informe o valor que apareceu no terminal para `$STACK`. Use o nome completo, incluindo o prefixo em minúsculas. O cliente verifica esse prefixo antes de alterar os dados da loja. Avance com **Next**.

![O modelo dispensa parâmetros adicionais.](images/infra-create-05.png)

*As configurações já estão no template, por isso não há parâmetros adicionais para preencher.*

Se a sua conta permitir, deixe em branco o campo opcional de função IAM. Para este teste, mantenha **Roll back all stack resources**. Assim, se a implantação falhar no meio do caminho, o CloudFormation tentará desfazer o que já criou. Se você optar por preservar os recursos, a tarefa do Fargate poderá continuar rodando e gerando custos.

![O rollback define o que acontece se a criação falhar.](images/infra-create-06.png)

*O rollback define o que acontece se a criação falhar.*

Antes de marcar a confirmação em **Capabilities**, vale conferir no [gerador](code/build.py) por que os dois servidores precisam de permissões diferentes. A Lambda só lê a tabela com `dynamodb:GetItem`. Já a tarefa do Fargate precisa também de `dynamodb:PutItem` para salvar o relatório. Se as permissões estiverem de acordo com o esperado, confirme a criação das funções IAM e avance.

![Sem essa confirmação, o CloudFormation bloqueia a implantação.](images/infra-create-07.png)

*Sem essa confirmação, o CloudFormation bloqueia a implantação.*

Na tela de revisão, compare o nome da stack, a região e o endereço do bucket com os valores do CloudShell. Ao clicar em **Submit**, você inicia a criação dos recursos. A partir daí, o balanceador e a tarefa do Fargate podem gerar cobranças.

![Confira a origem do modelo antes de enviar.](images/infra-create-08.png)

*O endereço do template deve apontar para o bucket que você acabou de criar.*

Enquanto a implantação avança, acompanhe a aba **Events**. Se aparecer `ROLLBACK_IN_PROGRESS`, procure o primeiro evento de falha e leia a coluna **Status reason**. É ali que você costuma encontrar a causa do problema.

![CREATE_IN_PROGRESS marca o início da criação.](images/infra-create-09.png)

*CREATE_IN_PROGRESS marca o início da criação.*

Deixe a aba **Resources** aberta. Os links da coluna **Physical ID** vão ajudar você a encontrar os recursos desta execução, mesmo que a conta tenha outras aplicações.

![Recursos independentes ficam disponíveis em momentos diferentes.](images/infra-create-10.png)

*Recursos independentes ficam disponíveis em momentos diferentes.*

### 3. Confira os dois caminhos de execução

Vamos começar pelo caminho mais longo, o que passa pelo contêiner. Em **ECS → Clusters → sua stack → Services**, compare a quantidade de tarefas desejadas com a de tarefas em execução. Se a primeira mostrar 1 e a segunda continuar em 0, procure nos eventos do serviço alguma falha de capacidade ou de download da imagem.

![A implantação pode estar ativa enquanto a tarefa inicia.](images/infra-console-19.png)

*A implantação pode estar ativa enquanto a tarefa inicia.*

Quando a tarefa aparecer como **Running** em **Tasks**, repare no IP público. Ele permite baixar a imagem sem um NAT Gateway. Quem pode acessar a porta da aplicação é definido pelo grupo de segurança, que só aceita esse tráfego do balanceador interno.

![Running confirma a inicialização do contêiner.](images/infra-console-20.png)

*Running confirma a inicialização do contêiner.*

A tarefa já está em execução, mas será que o balanceador consegue alcançá-la? Em **EC2 → Target groups**, escolha o grupo da stack e abra **Targets**. Aguarde o IP da tarefa aparecer como **Healthy**. Se isso não acontecer, confira a porta 8080 e os logs do contêiner.

![Healthy confirma que o balanceador alcança o serviço.](images/infra-console-38.png)

*Healthy confirma que o balanceador alcança o serviço.*

Volte ao CloudFormation e espere o status **CREATE_COMPLETE** em **Stack info**. Agora podemos conferir o que o cliente vai usar para se conectar.

![A stack está pronta para os testes.](images/infra-console-25.png)

*A stack está pronta para os testes.*

Em **Outputs**, você verá cinco valores. O cliente lê todos automaticamente. Para acompanhar os próximos passos pelo console, use `Pool` para localizar os usuários, `ApiUrl` para identificar a API e `Table` para encontrar os produtos.

![LogGroup aponta para os logs da tarefa. A Lambda tem um grupo próprio.](images/infra-console-24.png)

*LogGroup aponta para os logs da tarefa. A Lambda tem um grupo próprio.*

Vamos seguir o caminho de uma pessoa que acabou de entrar na loja. Em **Cognito → User pools**, localize o grupo indicado por `Pool`. Guarde o ID para comparar daqui a pouco com o emissor configurado no API Gateway.

![O emissor identifica o pool que autenticou o usuário.](images/infra-console-13.png)

*O emissor identifica o pool que autenticou o usuário.*

Em **Sign-up → Self-service sign-up**, confira se o cadastro por conta própria está desativado. Neste exemplo, o servidor reconhece o responsável pelo planejamento pelo nome `planner`. Se qualquer pessoa pudesse escolher esse nome ao se cadastrar, conseguiria gerar relatórios de reposição.

![Se qualquer pessoa pudesse registrar o nome planner, a autorização perderia o sentido.](images/infra-console-14.png)

*Neste laboratório, o administrador controla a criação dos usuários de teste.*

Agora abra **API Gateway → APIs** e selecione a API HTTP da stack. Compare a URL do estágio padrão com `ApiUrl`. É a esse endereço que o cliente acrescenta o caminho de cada servidor.

![Use o endpoint da API desta região.](images/infra-console-26.png)

*Use o endpoint da API desta região.*

Em **Routes**, expanda `POST /lambda` e `POST /ecs`. As duas rotas apontam para a mesma função Lambda. A diferença está no que a função faz depois de receber cada pedido.

![O caminho seleciona o servidor MCP.](images/infra-console-30.png)

*O caminho seleciona o servidor MCP.*

Para descobrir como a API reconhece um token da loja, vá a **Authorization → Manage authorizers**. O endereço do emissor deve terminar com o ID do grupo do Cognito, e o campo **Audience** deve incluir o `ClientId` de **Outputs**. Verifique se o autorizador está associado às duas rotas.

![O autorizador JWT verifica o token antes de executar a Lambda.](images/infra-console-31.png)

*O autorizador JWT verifica o token antes de executar a Lambda.*

Falta conferir onde os dados vão ficar. Em **DynamoDB → Tables**, procure a tabela indicada por `Table` e aguarde o estado **Active**. Vamos guardar produtos, pedidos e relatórios juntos. O prefixo de cada chave vai ajudar a distinguir os registros.

![A chave de partição pk identifica cada item.](images/infra-console-15.png)

*A chave de partição pk identifica cada item.*

### 4. Descubra as ferramentas e atualize o catálogo

![Descoberta MCP e uso das ferramentas pelo Bedrock](architecture/tools-pt.png)

1. Antes de perguntar pelo K42, o cliente se apresenta a cada servidor com `initialize` e pede a lista de ferramentas com `tools/list`.
2. As chamadas passam pelo API Gateway, que valida o token antes de encaminhá-las à Lambda.
3. Para montar o catálogo da rota `/lambda`, a função consulta no DynamoDB se a loja habilitou a busca por fornecedor.
4. Na etapa 6, o cliente usará esse catálogo para descrever a ferramenta escolhida no formato `toolSpec` do Bedrock.
5. Quando o Nova Micro devolver uma sugestão de uso em `toolUse`, o cliente vai conferir o nome da ferramenta e o código do produto.
6. Com os argumentos validados, o cliente enviará `tools/call` ao servidor que anunciou a ferramenta.

Por enquanto, vamos testar apenas a descoberta. No CloudShell, rode os dois comandos na ordem indicada. O primeiro, `seed`, prepara os dados da loja, desativa a busca por fornecedor e **reinicia o arquivo local `results.json`**. Se você repetir essa etapa, perderá os resultados anteriores desse arquivo.

O segundo, `discover`, entra como `planner`, consulta os dois catálogos e habilita a busca por fornecedor. Quando ele pedir as listas novamente, em qual delas você espera encontrar `get_supplier`?

Use um grupo do Cognito exclusivo para o laboratório. O script redefine as senhas dos usuários de teste a cada login.

```bash
python3 lab.py "$STACK" seed
python3 lab.py "$STACK" discover
```

![A Lambda passa de quatro para cinco ferramentas. O pedido A17 já foi enviado.](images/infra-verify-27.png)

*Depois da atualização, o catálogo da Lambda passa de quatro para cinco ferramentas. A nova opção é a consulta de fornecedor.*

### 5. Teste o acesso e acompanhe um relatório

![Permissões e ciclo de vida do relatório](architecture/jobs-pt.png)

1. Para testar a mesma operação com permissões diferentes, o cliente obtém no Cognito um token para o vendedor e outro para o responsável pelo planejamento.
2. Em cada tentativa, o cliente envia o token correspondente no cabeçalho `Authorization`, com o prefixo `Bearer`.
3. A Lambda usa os dados do token já validado para verificar se o usuário é `planner`. Para o serviço privado, basta informar se ele tem essa permissão.
4. Ao receber a chamada pelo ALB, o contêiner confere se o perfil pode usar a ferramenta solicitada.
5. Se puder, o servidor registra a solicitação como pendente e devolve um identificador. Enquanto isso, uma tarefa em segundo plano calcula a reposição e salva o resultado.
6. Com esse identificador, o cliente pode consultar o andamento. O servidor busca no DynamoDB a versão mais recente do relatório.

Lembra que a ferramenta de relatório não aparece para o vendedor? Vamos testar o que acontece se ele tentar chamá-la pelo nome. O comando também envia requisições sem token e com um token inválido. Observe em que ponto cada tentativa é interrompida.

```bash
python3 lab.py "$STACK" security
```

![Tokens ausentes ou inválidos geram 401. O viewer autenticado recebe um erro JSON-RPC dentro de HTTP 200.](images/infra-verify-28.png)

*O API Gateway rejeita tokens ausentes ou inválidos com HTTP 401. Já a chamada do vendedor chega ao servidor, que devolve um erro JSON-RPC mesmo com HTTP 200.*

Em **Cognito → Users**, procure `viewer` e `planner`. Os dois conseguem entrar na aplicação. Para descobrir por que só um gerou o relatório, precisamos olhar a permissão verificada pelo servidor MCP.

![Os dois usuários estão habilitados e têm permissões diferentes.](images/infra-console-42.png)

*Os dois usuários estão habilitados e têm permissões diferentes.*

Em **DynamoDB → Explore items**, escolha a tabela do laboratório e clique em **Scan → Run**. Procure a chave com o prefixo `JOB#`. O trecho seguinte é o identificador que o cliente recebeu. A tabela de teste é pequena, então podemos percorrê-la inteira. Em produção, prefira buscar o item diretamente pela chave.

![O trabalho chegou a DONE. Na mesma tabela estão os dois produtos, o pedido e a configuração do fornecedor.](images/infra-verify-37.png)

*O trabalho chegou a DONE. Na mesma tabela estão os dois produtos, o pedido e a configuração do fornecedor.*

### 6. O estoque vai durar mais uma semana?

Chegou a hora de voltar à pergunta da equipe de planejamento. Para cada produto, o StockPilot pede ao Nova Micro que use primeiro `check_inventory` e depois `forecast_demand`, em chamadas separadas a `Converse`. Com os dois resultados, pede uma conclusão em uma frase pelo `ConverseStream`.

Repare que há duas credenciais nessa conversa. O cliente usa as permissões IAM do CloudShell para chamar o Bedrock diretamente, sem criar um endpoint dedicado, e o token do Cognito para acessar a API HTTP.

```bash
python3 lab.py "$STACK" chat
```

![Leia os dois resultados antes de confiar na frase gerada.](images/infra-verify-29.png)

*Para o K42, compare a quantidade disponível com a previsão de vendas antes de ler a última linha.*

**Você compraria mais teclados?** Temos 8 unidades e esperamos vender 21. A conta é `8 − 21 = −13`. Ou seja, **faltam 13 teclados**. Na nossa execução, o modelo disse que sobrariam 13. As duas consultas estavam certas, mas a interpretação do saldo saiu invertida.

O relatório de reposição chegou à quantidade correta porque o servidor fez a conta em código. É por isso que vale separar o cálculo da explicação que o modelo apresenta à equipe.

Na geração da frase final, o primeiro trecho chegou em 235 ms para o K42 e em 244 ms para o M10. Esses tempos não incluem as consultas anteriores. Tanto a redação quanto a latência podem variar na sua execução.

### 7. Quanto tempo leva a mesma consulta em cada servidor?

Para comparar os caminhos, vamos pedir a mesma informação aos dois servidores. O teste consulta o estoque do K42 com o mesmo usuário e a mesma tabela. São quatro lotes de 18 chamadas, um para cada combinação de rota e concorrência (um ou três clientes). Como já usamos os servidores na descoberta, estamos medindo o comportamento após as primeiras chamadas.

```bash
python3 lab.py "$STACK" benchmark
```

![Cada linha mostra média e p95 em milissegundos e requisições por segundo.](images/infra-verify-32.png)

*Cada linha mostra a latência média, o percentil 95 (p95) em milissegundos e a quantidade de requisições por segundo.*

Até aqui, usamos o cliente do projeto. Será que um cliente criado com o SDK oficial do MCP para Python consegue fazer a mesma consulta? Vamos testá-lo em um ambiente virtual para manter as dependências separadas das ferramentas do CloudShell. Use Python 3.11 ou superior para criar esse ambiente.

```bash
python3 -m venv .venv
.venv/bin/pip install -q 'mcp==1.30.0' boto3
.venv/bin/python code/verify_sdk.py "$STACK"
```

![Os dois clientes negociaram a versão 2025-06-18 e leram oito unidades do K42.](images/infra-verify-40.png)

*Os dois clientes negociaram a versão 2025-06-18 e leram oito unidades do K42.*

### 8. Investigue uma chamada

Se o estoque retornado parecesse estranho, por onde você começaria a investigação? Em **CloudWatch → Log groups → /aws/lambda/sua-stack**, procure `check_inventory`. Você também pode usar o filtro abaixo no CloudShell. Guarde o `id` do JSON-RPC para localizar a mesma chamada na tela **Execution Trace** do painel que vamos gerar.

```bash
aws logs filter-log-events --log-group-name "/aws/lambda/$STACK" \
  --filter-pattern 'check_inventory' --max-items 5 --query 'events[].message' --output text
```

![O log relaciona o ID da solicitação ao servidor, à ferramenta e ao resultado da busca.](images/infra-verify-35.png)

*O log relaciona o ID da solicitação ao servidor, à ferramenta e ao resultado da busca.*

Agora procure no X-Ray os rastros da Lambda coletados nos últimos 15 minutos. Eles podem demorar alguns minutos para aparecer. Use o ID do X-Ray para investigar o tempo gasto na AWS e o `id` do JSON-RPC para associar a chamada da ferramenta à resposta.

```bash
aws xray get-trace-summaries --start-time $(date -u -d '15 minutes ago' +%s) \
  --end-time $(date -u +%s) --filter-expression "service(\"$STACK\")" \
  --query 'TraceSummaries[:5].[Id,Duration,HasError]' --output table
```

![As durações cobrem a atividade amostrada da Lambda. O contêiner não tem instrumentação do X-Ray.](images/infra-verify-36.png)

*As durações cobrem a atividade amostrada da Lambda. O contêiner não tem instrumentação do X-Ray.*

Os dois primeiros comandos conferem os resultados e geram seu painel local. O último procura `Init Duration` nos logs da Lambda. Se encontrar esse campo, compare o horário com o da chamada investigada antes de atribuir a demora à inicialização.

```bash
python3 code/validate.py results.json
python3 report.py results.json
aws logs filter-log-events --log-group-name "/aws/lambda/$STACK" \
  --filter-pattern '"Init Duration"' --query 'events[:3].message' --output text
```

![O validador confere o relatório, a negativa de acesso e as amostras. A inicialização levou cerca de meio segundo.](images/infra-verify-41.png)

*O validador confere o relatório, a negativa de acesso e as amostras. A inicialização levou cerca de meio segundo.*

### 9. Explore sua execução no StockPilot

No CloudShell, escolha **Actions → Download file** e cole o caminho completo de `report.html` que apareceu no terminal. Baixe o arquivo e abra-o no navegador. O painel mostra os dados que você acabou de coletar em `results.json`. Pode navegar à vontade, pois ele não faz novas chamadas à AWS.

Se quiser comparar com a nossa execução, baixe o [painel de exemplo](report.html) pelo botão **Download raw file** no GitHub. Outra opção é rodar `python3 report.py` sem argumentos em uma cópia local do projeto. Nesse caso, o script usa os dados gravados em `sample/run.json`.

Comece em **Chat → K42**. Em **Verified balance**, você encontra o saldo calculado pelo código. Em **Raw model output**, aparece a frase que o modelo gerou. Se a equipe seguisse apenas essa frase, faria o pedido de reposição certo?

![O saldo calculado mostra que faltam 13 teclados.](images/app-a1.png)

*O saldo calculado mostra que faltam 13 teclados.*

Agora selecione **M10**. Temos 32 mouses em estoque e a previsão é vender 10. O que o relatório deve recomendar nesse caso?

![Com sobra de 22 unidades, a reposição é zero.](images/app-a2.png)

*Sobram 22 mouses. Como o estoque já cobre a demanda prevista, a quantidade a comprar é zero.*

Em **Tool Explorer → Initial discovery**, procure `check_inventory` nas duas colunas. Se o cliente guardasse apenas o nome da ferramenta, como saberia para onde enviar a próxima consulta? É por isso que ele registra também o servidor de origem.

![O planner começou com quatro ferramentas na Lambda e cinco no Fargate.](images/app-a3.png)

*O planner começou com quatro ferramentas na Lambda e cinco no Fargate.*

Mude para **After refresh** e procure `get_supplier`. Lembra do `listChanged: false` na inicialização? O cliente só descobriu a nova ferramenta porque repetiu `tools/list` depois que a configuração mudou.

![A nova ferramenta aparece sem uma nova implantação da Lambda.](images/app-a4.png)

*A nova ferramenta aparece sem uma nova implantação da Lambda.*

Em **Input schemas**, compare os campos `required` e `additionalProperties`. O primeiro indica quais dados precisam estar presentes. Quando o segundo vale `false`, a ferramenta só aceita os campos previstos no esquema.

![Os dois campos são strings, mas sku e job têm funções distintas.](images/app-a5.png)

*Para consultar o fornecedor, envie o código do produto em `sku`. Para acompanhar um relatório, use o identificador da solicitação em `job`.*

Para rever a conversa desde o início, abra **Execution Trace → Initialize** e compare as versões do protocolo. Depois selecione **Notification**. A confirmação de inicialização é uma notificação, por isso você não verá um resultado JSON-RPC nessa etapa. Neste laboratório, usamos um subconjunto do transporte Streamable HTTP com JSON, sem sessões nem SSE.

![A inicialização define a versão do protocolo e os recursos disponíveis.](images/app-a6.png)

*A inicialização define a versão do protocolo e os recursos disponíveis.*

Em **Inventory**, procure o mesmo `id` na solicitação e na resposta. Dentro de `content`, você verá o resultado da ferramenta em formato de texto. Localize a quantidade em estoque para o K42.

![A Lambda devolve o estoque atual do K42.](images/app-a7.png)

*A Lambda devolve o estoque atual do K42.*

Passe para **Forecast**. Continuamos consultando o K42, mas agora é o contêiner que recebe o pedido e calcula a previsão para os próximos sete dias.

![O Fargate devolve uma demanda prevista de 21 unidades.](images/app-a8.png)

*O Fargate devolve uma demanda prevista de 21 unidades.*

Em **Invalid input**, o cliente enviou `{}` como argumento. Volte ao esquema de `check_inventory` e veja qual campo precisaria incluir para que a consulta chegasse à tabela.

![O servidor rejeita a ausência do campo com o código −32602.](images/app-a9.png)

*O servidor rejeita a ausência do campo com o código −32602.*

Em **Security**, compare as chamadas de **Viewer** e **Planner**. Neste projeto, uma ferramenta indisponível para o perfil e um argumento inválido podem gerar o mesmo código de erro. Leia a mensagem e confira quem fez a chamada antes de decidir se precisa corrigir os dados ou revisar a permissão.

![O status HTTP sozinho não confirma a execução da ferramenta.](images/app-a10.png)

*O status HTTP sozinho não confirma a execução da ferramenta.*

Abra **Report jobs** e procure o identificador que veio depois de `JOB#` no DynamoDB. Se o primeiro status já for `DONE`, o cálculo terminou antes da primeira consulta.

Há uma limitação nessa implementação. Se o contêiner parar durante o cálculo, o relatório pode ficar pendente. Em uma aplicação que precisa retomar o trabalho após falhas, uma opção é usar uma fila e um consumidor idempotente, capaz de repetir a operação sem duplicar o resultado.

![O relatório sugere 13 unidades sem emitir um pedido de compra.](images/app-a11.png)

*O relatório sugere 13 unidades sem emitir um pedido de compra.*

Para fechar a comparação, abra **Performance**. Com três clientes simultâneos, medimos 21,82 requisições por segundo pela rota `/lambda` e 28,85 pela `/ecs`. A segunda rota também passa pela Lambda e pelo balanceador. Os números refletem todo esse caminho.

Dá para escolher a infraestrutura com base nesse teste? Com apenas 18 amostras por lote, o método usado no código escolhe a maior latência observada como p95. Antes de tomar uma decisão, repita a medição com mais chamadas e uma carga parecida com a da sua aplicação.

![Compare os caminhos completos sob a mesma carga.](images/app-a12.png)

*Compare os caminhos completos sob a mesma carga.*

### 10. Remova os recursos

Depois de salvar o painel no seu computador, você já pode remover os recursos. Em **CloudFormation → Stacks**, localize a stack pelo nome que anotou na etapa 1. Selecione apenas essa stack, clique em **Delete** e confirme a exclusão normal. Deixe que o CloudFormation remova as funções IAM, pois ele ainda precisa delas para liberar as interfaces de rede.

![A exclusão ocorre em etapas. Aguarde DELETE_COMPLETE na própria stack.](images/infra-cleanup-44.png)

*A exclusão ocorre em etapas. Aguarde DELETE_COMPLETE na própria stack.*

Lembra que criamos o bucket antes de implantar a stack? Por isso ele continua na conta. Em **S3 → Buckets**, abra o bucket identificado por `$BUCKET` e exclua o objeto `stockpilot.json`. Volte à lista de buckets, selecione o bucket vazio e confirme a exclusão pelo nome.

No mesmo terminal, rode os comandos abaixo. Procure `DELETE_COMPLETE` na linha da stack e `0` na última saída. O zero indica que não há mais um bucket com aquele nome na conta. Se a stack mostrar `DELETE_FAILED`, consulte **Events** e resolva a dependência indicada antes de tentar novamente.

```bash
echo "$STACK $BUCKET"
aws cloudformation list-stacks --query "StackSummaries[?StackName=='$STACK'].[StackName,StackStatus]" --output table
aws s3api list-buckets --query "length(Buckets[?Name=='$BUCKET'])"
```

## Dicas para o exame · AIP-C01

- **Descoberta e autorização.** Se a questão pedir que apenas alguns usuários gerem relatórios, lembre do teste com o vendedor. Filtrar `tools/list` ajuda a apresentar as opções certas. A verificação em `tools/call` é o que impede uma chamada direta sem permissão.
- **Streaming e processamento assíncrono.** Para exibir a resposta do chat enquanto o modelo escreve, usamos streaming. Para permitir que o usuário volte mais tarde e consulte um relatório, devolvemos um identificador.
- **Escolha do gateway.** Se o objetivo for centralizar ferramentas em um ponto de acesso MCP gerenciado, considere o Amazon Bedrock AgentCore Gateway. No StockPilot, o API Gateway recebe as chamadas HTTP e valida o JWT. Nosso código implementa as operações do MCP.

## Resumo

A loja tinha oito teclados e precisava de mais 13 para cobrir a demanda prevista. Para chegar a essa decisão, o StockPilot consultou dois servidores MCP e respeitou as permissões de quem fez o pedido.

O detalhe que mais importa para a equipe de planejamento apareceu no fim. Na nossa execução, o modelo recebeu os números certos e mesmo assim trocou falta por sobra. Ao calcular a reposição no servidor, conseguimos conferir a recomendação antes que alguém tomasse uma decisão de compra.

[Código](code/README.md) · [MCP](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) · [Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/tool-use.html) · [AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html) · [Fargate](https://aws.amazon.com/fargate/pricing/) · [ELB](https://aws.amazon.com/elasticloadbalancing/pricing/) · [IPv4](https://aws.amazon.com/vpc/pricing/)
