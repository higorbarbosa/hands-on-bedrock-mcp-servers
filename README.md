# Hands-on | Building MCP Servers with Amazon Bedrock, AWS Lambda and Amazon ECS
[Português (Brasil)](README.pt-BR.md) · **StockPilot** · AIP-C01 · Skill 2.1.7

When you ask a store associate whether an item is available, they check the inventory system. How can an AI assistant do the same thing without getting access to the database credentials?

One way is to use the **Model Context Protocol (MCP)**. This open protocol defines how an AI application discovers available tools, learns what inputs they need and calls them.

For example, an **MCP server** can offer a tool called `check_inventory` and specify that it requires a product code (`sku`). The **MCP client** in the application uses that description to request a stock check. The server handles the database query.

## Meet StockPilot

Imagine you work for a retailer that carries hundreds of products. Every week, the planning team compares current stock with recent sales to decide what to reorder. The math is simple for one item. Gathering the numbers from several systems and repeating the process across the catalog takes time.

To explore how an AI assistant could help, we built **StockPilot**, a fictional inventory planning application. Let’s follow the team as they decide whether to reorder the K42 travel keyboard.

- How many K42 keyboards do we have on hand?
- How many did we sell over the past seven days?
- If sales continue at that pace, how many should we order for next week?

StockPilot uses Amazon Bedrock and two MCP servers to answer these questions. Both a store associate (`viewer`) and a planner (`planner`) can look up the numbers. Only the planner can generate a replenishment report. The team still decides whether to place an order.

You’ll deploy the servers on AWS and run prepared queries in CloudShell. Then you’ll open a dashboard in your browser to compare the model’s answer with the calculation in the report.

## Two paths to the same inventory

![Inventory request paths](architecture/architecture-en.png)

1. CloudShell sends a signed-in user's request to the HTTP API.
2. API Gateway validates the JWT and invokes Lambda.
3. On `/lambda`, the function reads the SKU directly from DynamoDB.
4. On `/ecs`, the same function forwards the request to a fixed internal load balancer.
5. The ALB accepts HTTP on port 80 from Lambda and forwards it to port 8080 on Fargate.
6. The container reads the sales history. For this exercise next week’s demand equals the last seven days of sales.

```mermaid
flowchart LR
  Cognito -->|JWT| CloudShell
  CloudShell <-->|Converse| Bedrock
  CloudShell -->|MCP| API[API Gateway] --> Lambda
  Lambda -->|/lambda| DynamoDB
  Lambda -->|/ecs| ALB --> Fargate --> DynamoDB
```

## Before you start

- [ ] Use an AWS sandbox in **US East (N. Virginia)**, `us-east-1`. Allow about 45 minutes plus cleanup. No previous lab or local CLI required.
- [ ] Check access to CloudShell, S3, CloudFormation, IAM role creation and passing, VPC, ELB, ECS, Lambda, API Gateway, Cognito, DynamoDB, CloudWatch Logs and X-Ray. You need room for a VPC, an ALB and one Fargate task.
- [ ] In Bedrock → Model catalog, check Amazon Nova Micro. Your CloudShell identity needs `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream`. Use only synthetic data.

**Cost.** Budget under US$1 for one short run at the sample volume. One 0.25 vCPU / 0.5 GB Linux task, the internal ALB and one public IPv4 together cost roughly US$0.04 per hour before capacity units, model calls, logs and requests. This is an estimate. The task and ALB keep accruing charges after you close the browser. Skip to cleanup if you stop early.

## Walkthrough

### 1. Prepare the template in CloudShell

#### Explore the project

📂 **hands-on-bedrock-mcp-servers/**<br>
├─ 📄 [`stockpilot.json`](stockpilot.json) — the CloudFormation template, with both servers already packaged.<br>
├─ 📄 [`code/server.py`](code/server.py) — the tool implementations, including the stock lookup and demand forecast.<br>
├─ 📄 [`lab.py`](lab.py) — the client you’ll run in CloudShell to sign in and test both roles.<br>
└─ 📄 [`report.py`](report.py) — combines the [dashboard template](code/view.html) with your results in `results.json`.

#### ☁️ What will we create on AWS?

You can deploy the entire architecture from one file, `stockpilot.json`. You’ll upload it to a temporary S3 bucket and give CloudFormation the file’s URL. CloudFormation creates and manages the resources in the template as a group called a *stack*.

- **Access.** Cognito signs users in and API Gateway validates their tokens on both routes.
- **Processing.** Lambda handles stock checks directly. For demand forecasts, it forwards the request through an internal load balancer to the ECS service on Fargate.
- **Storage.** A DynamoDB table holds product data, sales history and replenishment reports.

The stack also includes a VPC, two subnets, security groups, a DynamoDB gateway endpoint and log groups. Lambda has active X-Ray tracing. The load balancer and Fargate task start accruing charges during deployment. You’ll delete the temporary bucket separately because it sits outside the stack.

#### Check your session and download the project

Open [CloudShell](https://console.aws.amazon.com/cloudshell/home?region=us-east-1) from the console toolbar. Keep this terminal open throughout. The second command prints the length of your account ID so you can check the session privately.

```bash
export AWS_DEFAULT_REGION=us-east-1
aws sts get-caller-identity --query 'length(Account)'
aws --version
python3 -V
```

![CloudShell returns 12 for a valid account ID.](images/infra-create-00.png)

*CloudShell returns 12 for a valid account ID.*

Generate unique names and save both values for cleanup. Clone the repository and enter the new directory.

```bash
export STACK=stockpilot-$(openssl rand -hex 3)
export BUCKET=$STACK-$(openssl rand -hex 6)
echo "$STACK $BUCKET"
git clone --depth 1 https://github.com/higorbarbosa/hands-on-bedrock-mcp-servers.git "$STACK"
cd "$STACK"
```

#### Check your working directory

You’re in the folder named after your future stack. So far you’ve only downloaded files. Run the following from this folder and keep it as your working directory throughout the lab.

```bash
pwd
ls -1
ls -1 code sample
```

The path printed by `pwd` should end in the value of `$STACK`. If you don’t see both `lab.py` and `stockpilot.json`, return to the repository root before continuing.

To try the [validator](code/validate.py) before deploying anything, run `python3 code/validate.py`. With no arguments, it checks the [sample run](sample/run.json) offline. Save the [official SDK test](code/verify_sdk.py) for step 7 because it calls the live servers.

If you change the server code or infrastructure, run `python3 code/build.py` before uploading the template. The [build script](code/build.py) packages your changes into the Lambda function and ECS task definition.

#### How do the MCP servers work?

Open [rpc in server.py](code/server.py#L45-L76). The following excerpts are for reading. The client first sends initialize. Both servers return their protocol version and advertise tool support. With listChanged set to false, the client must request a fresh list when the catalog changes.

```python
if method=="initialize":
    return reply(dict(protocolVersion=VERSION,capabilities={"tools":{"listChanged":False}},
                      serverInfo={"name":"stockpilot-"+backend,"version":"1.0"}))
```

For tools/list, the server chooses a catalog based on the backend and filters it by caller. Notice what happens to the report tools when the user is a viewer.

```python
if not manager:
    for n in ["generate_restock_report","get_job_status"]:tools.pop(n,None)
if method=="tools/list":return reply({"tools":[spec(k,v) for k,v in tools.items()]})
```

When tools/call arrives, the server checks the name against the allowed set again, validates the arguments and only then calls the implementation. Try tracing check_inventory with a missing sku. The request stops before the database lookup.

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

#### How does Amazon Bedrock use a tool?

In [the chat command](lab.py#L112-L130), the client maps the name, description and MCP input schema to a Bedrock toolSpec. It offers one tool per Converse call. For K42, it asks for stock first and demand second.

```python
tool=dict(name=name,description=spec['description'],inputSchema={'json':spec['inputSchema']})
response=br.converse(modelId='amazon.nova-micro-v1:0',messages=messages,
  toolConfig=dict(tools=[dict(toolSpec=tool)],toolChoice={'any':{}}),inferenceConfig=dict(maxTokens=120,temperature=0))
```

Nova Micro proposes a toolUse. The client checks the name and SKU before sending tools/call. The assertions below are lab checks. In production, enforce validation with explicit error handling even when Python optimizations are enabled.

```python
msg=response['output']['message']
use=next(block['toolUse'] for block in msg['content'] if 'toolUse' in block)
assert use['name']==name and use['input']=={'sku':sku},use
data=call(h,name,use['input'])[0]
```

The host combines both numbers in a new ConverseStream prompt. You’ll compare that sentence with the balance calculated in code. First, validate the template. This checks its structure and reports the required capabilities without deploying resources.

```bash
aws cloudformation validate-template --template-body file://stockpilot.json --query '[Description,Capabilities]'
```

![CAPABILITY_IAM tells us to review the execution roles.](images/infra-create-02.png)

*CAPABILITY_IAM tells us to review the execution roles.*

Create a private staging bucket and copy just the template. Keep Block Public Access enabled. Copy the URL printed on the last line.

```bash
aws s3 mb "s3://$BUCKET" && aws s3 cp stockpilot.json "s3://$BUCKET/"
echo "https://$BUCKET.s3.us-east-1.amazonaws.com/stockpilot.json"
```

![The bucket sits outside the stack. We’ll remove it separately.](images/infra-create-03.png)

*The bucket sits outside the stack. We’ll remove it separately.*

### 2. Deploy through CloudFormation

Open **CloudFormation → Stacks → Create stack → With new resources**. Select **Choose an existing template** and **Amazon S3 URL**, paste the URL and choose **Next**.

![Choose the S3 option to reuse the uploaded file.](images/infra-create-01.png)

*Choose the S3 option to reuse the uploaded file.*

Enter the value printed for `$STACK` in **Stack name**. Keep the lowercase prefix. The client checks it before touching any data. Choose **Next**.

![The template needs no additional parameters.](images/infra-create-05.png)

*The template needs no additional parameters.*

Leave the optional IAM role blank when your sandbox permits it. Keep **Roll back all stack resources** selected. Preserving successful resources after a failure can leave a running task behind.

![Rollback controls what happens when provisioning fails.](images/infra-create-06.png)

*Rollback controls what happens when provisioning fails.*

Scroll to **Capabilities**. Review the permissions in [the builder](code/build.py). Lambda reads the table with `dynamodb:GetItem`. The ECS task also needs `dynamodb:PutItem` to save reports. Acknowledge IAM creation and choose **Next**.

![Without acknowledgment, CloudFormation blocks the deployment.](images/infra-create-07.png)

*Without acknowledgment, CloudFormation blocks the deployment.*

Check the bucket, region and name one last time. Scroll down and choose **Submit**.

![Review the source before submitting.](images/infra-create-08.png)

*Review the source before submitting.*

Open **Events** and refresh. If rollback starts, find the earliest failed resource and read **Status reason** before retrying.

![CREATE_IN_PROGRESS marks the start of provisioning.](images/infra-create-09.png)

*CREATE_IN_PROGRESS marks the start of provisioning.*

Switch to **Resources**. Use the physical IDs here to open the components below. Keep the stack tab open so you can return to it.

![Independent resources can become available at different times.](images/infra-create-10.png)

*Independent resources can become available at different times.*

### 3. Check both execution paths

Open **ECS → Clusters → your stack → Services**. The service asks ECS to maintain one task. If it stays at zero, inspect the service events for image pull or capacity errors.

![A deployment can be active while the task is starting.](images/infra-console-19.png)

*A deployment can be active while the task is starting.*

Under **Tasks**, look for **Running**. The public IP lets the task pull its image without a NAT gateway. The security group restricts application traffic to the ALB.

![Running confirms the container started.](images/infra-console-20.png)

*Running confirms the container started.*

In **EC2 → Target groups**, select the group linked to this stack and open **Targets**. Wait for one healthy IP. If it stays unhealthy, check port 8080 and the task logs.

![Healthy confirms the load balancer can reach the service.](images/infra-console-38.png)

*Healthy confirms the load balancer can reach the service.*

Return to **Stack info** and wait for **CREATE_COMPLETE** before running the client.

![The stack is ready for testing.](images/infra-console-25.png)

*The stack is ready for testing.*

Open **Outputs**. The client reads all five values automatically. Use Table, Pool and ApiUrl to find your resources in the console.

![LogGroup points to the task logs. Lambda has its own log group.](images/infra-console-24.png)

*LogGroup points to the task logs. Lambda has its own log group.*

Open **Cognito → User pools** and select the pool from Outputs. Compare its ID with the final segment of the token issuer URL.

![The issuer identifies the pool that authenticated the user.](images/infra-console-13.png)

*The issuer identifies the pool that authenticated the user.*

Open **Sign-up** and scroll to **Self-service sign-up**. Leave it disabled. The lab grants privileges by username, so only an administrator should create these identities.

![Allowing users to claim the planner name would undermine the exercise.](images/infra-console-14.png)

*Allowing users to claim the planner name would undermine the exercise.*

In **API Gateway → APIs**, open the HTTP API. Find its default stage. The URL already includes everything before the route.

![Use the API endpoint from this region.](images/infra-console-26.png)

*Use the API endpoint from this region.*

Open **Routes**. Expand both paths. Each accepts POST and invokes the same Lambda entry point.

![The path selects the MCP backend.](images/infra-console-30.png)

*The path selects the MCP backend.*

Under **Authorization → Manage authorizers**, inspect the issuer and audience. Compare them with the pool and client ID from Outputs. Check the attachment on both routes.

![The JWT authorizer checks the token before Lambda runs.](images/infra-console-31.png)

*The JWT authorizer checks the token before Lambda runs.*

Finally, open **DynamoDB → Tables** and select the table from Outputs. Check that it is active. We’ll use prefixes to keep products, orders and jobs in one table.

![The partition key pk identifies each item.](images/infra-console-15.png)

*The partition key pk identifies each item.*

### 4. Discover tools and refresh the catalog

![MCP discovery and Bedrock tool use](architecture/tools-en.png)

1. The client initializes each server and requests its catalog.
2. The gateway passes the authenticated request to Lambda.
3. Lambda checks whether the supplier feature is enabled in DynamoDB.
4. Later, the client maps a selected MCP schema to a Bedrock `toolSpec`.
5. Nova Micro proposes a `toolUse`. The client checks the name and SKU.
6. The client sends `tools/call` to the route that offered that tool.

Back in CloudShell, run these commands in order. **seed resets results.json** and removes the supplier flag. The next command creates the disposable planner, lists both catalogs, enables the flag and lists again. Use a dedicated pool because the script resets test passwords on each login.

```bash
python3 lab.py "$STACK" seed
python3 lab.py "$STACK" discover
```

![Lambda goes from four tools to five. The order A17 has already shipped.](images/infra-verify-27.png)

*Lambda goes from four tools to five. The order A17 has already shipped.*

### 5. Test access and follow a report

![Report permissions and lifecycle](architecture/jobs-en.png)

1. Cognito issues access tokens for two test identities.
2. CloudShell includes the bearer token in the request.
3. Lambda reads verified claims and derives planner access. It passes only a role flag to the private backend.
4. The ALB forwards the call. The container checks tool permissions again.
5. Fargate stores a queued job and a background thread writes the result.
6. On a later status request, DynamoDB returns the saved item to the container.

Run the access checks. Predict which calls will reach the server. The script also tries to call a hidden tool directly as viewer.

```bash
python3 lab.py "$STACK" security
```

![Missing and invalid tokens return 401. A signed-in viewer gets a JSON-RPC error inside HTTP 200.](images/infra-verify-28.png)

*Missing and invalid tokens return 401. A signed-in viewer gets a JSON-RPC error inside HTTP 200.*

In **Cognito → Users**, confirm both users exist. Both can authenticate. The server decides which actions each can take.

![Both users are enabled even though their permissions differ.](images/infra-console-42.png)

*Both users are enabled even though their permissions differ.*

In **DynamoDB → Explore items**, select the lab table and choose **Scan → Run**. Find the key starting with JOB#. A small scan works here. In a real application, query the known key directly.

![The job reached DONE alongside two products, one order and the feature flag.](images/infra-verify-37.png)

*The job reached DONE alongside two products, one order and the feature flag.*

### 6. Will the stock last another week?

The `chat` command runs the K42 keyboard scenario first, then repeats it for the M10 mouse. For each product, subtract projected demand from current stock before reading the model’s answer.

Notice which credentials the client uses. It calls Bedrock directly with the CloudShell IAM identity and sends the Cognito token to the HTTP API. You don’t need to provision a dedicated model endpoint.

```bash
python3 lab.py "$STACK" chat
```

![Read the two tool results before trusting the generated sentence.](images/infra-verify-29.png)

*Read the two tool results before trusting the generated sentence.*

**Did you catch the sign error?** In our run the model described a surplus of 13 keyboards. Eight on hand minus 21 expected sales leaves **−13**. The report correctly requested 13 units. The first text arrived in 235 ms for K42 and 244 ms for M10, measured only during final generation. Your wording and timings may differ.

### 7. Measure the two paths

Run four batches of 18 inventory reads. We keep the SKU, identity and table fixed and change only the path and number of client workers. Discovery has already warmed the endpoints.

```bash
python3 lab.py "$STACK" benchmark
```

![Each row reports the mean and p95 in milliseconds plus requests per second.](images/infra-verify-32.png)

*Each row reports the mean and p95 in milliseconds plus requests per second.*

Cross-check both servers with the official Python SDK. A virtual environment isolates its dependencies from the AWS CLI. If CloudShell has an older Python, use Python 3.11 or newer to create the environment.

```bash
python3 -m venv .venv
.venv/bin/pip install -q 'mcp==1.30.0' boto3
.venv/bin/python code/verify_sdk.py "$STACK"
```

![Both clients negotiated 2025-06-18 and read eight units of K42.](images/infra-verify-40.png)

*Both clients negotiated 2025-06-18 and read eight units of K42.*

### 8. Investigate a request

Open **CloudWatch → Log groups → /aws/lambda/your-stack**. Search across streams for `check_inventory`. Here is the equivalent CloudShell filter. Match the JSON-RPC id with the request in Execution Trace later.

```bash
aws logs filter-log-events --log-group-name "/aws/lambda/$STACK" \
  --filter-pattern 'check_inventory' --max-items 5 --query 'events[].message' --output text
```

![The log links the request ID to the backend, tool and lookup outcome.](images/infra-verify-35.png)

*The log links the request ID to the backend, tool and lookup outcome.*

Look for sampled Lambda traces over the last 15 minutes. Allow a few minutes for delivery. A trace ID identifies an AWS trace, whereas the JSON-RPC id pairs a request with its response.

```bash
aws xray get-trace-summaries --start-time $(date -u -d '15 minutes ago' +%s) \
  --end-time $(date -u +%s) --filter-expression "service(\"$STACK\")" \
  --query 'TraceSummaries[:5].[Id,Duration,HasError]' --output table
```

![These durations cover sampled Lambda activity. The container has no X-Ray instrumentation.](images/infra-verify-36.png)

*These durations cover sampled Lambda activity. The container has no X-Ray instrumentation.*

Validate the calculations, generate the local app and check for Lambda initialization overhead. An Init Duration line alone cannot tell you which benchmark request was slow.

```bash
python3 code/validate.py results.json
python3 report.py results.json
aws logs filter-log-events --log-group-name "/aws/lambda/$STACK" \
  --filter-pattern '"Init Duration"' --query 'events[:3].message' --output text
```

![The validator checks the report, access denial and inventory samples. Initialization took about half a second.](images/infra-verify-41.png)

*The validator checks the report, access denial and inventory samples. Initialization took about half a second.*

### 9. Explore your run in StockPilot

Choose **CloudShell → Actions → Download file**, paste the absolute path printed for `report.html`, download it and open it in a browser. The app replays your recorded responses locally. Clicking through the views incurs no AWS charges. To inspect our run offline, download [report.html](report.html) using GitHub’s **Download raw file** or run `python3 report.py` from the cloned repository.

In **Chat**, select **K42**. Compare Verified balance with Raw model output. A valid tool call can still lead to a bad business recommendation.

![The verified balance flags a shortage of 13 keyboards.](images/app-a1.png)

*The verified balance flags a shortage of 13 keyboards.*

Switch to **M10**. This time the store has 32 mice and expects to sell ten. How many should it reorder?

![A surplus of 22 means zero units to reorder.](images/app-a2.png)

*A surplus of 22 means zero units to reorder.*

Open **Tool Explorer → Initial discovery**. Find check_inventory on both sides. The host must retain the server name to disambiguate identical tool names.

![Four Lambda tools and five Fargate tools were initially available to the planner.](images/app-a3.png)

*Four Lambda tools and five Fargate tools were initially available to the planner.*

Select **After refresh**. Look for get_supplier. Both servers advertise `listChanged: false`, so the client explicitly repeats tools/list after changing the flag.

![The new tool appears without redeploying Lambda.](images/app-a4.png)

*The new tool appears without redeploying Lambda.*

Choose **Input schemas**. Read required and additionalProperties. A supplier lookup expects a product code. A status lookup needs the job identifier.

![Both fields are strings, but sku and job serve different purposes.](images/app-a5.png)

*Both fields are strings, but sku and job serve different purposes.*

Open **Execution Trace → Initialize**. Compare the protocol version on both sides. Select **Notification** to see the acknowledgment without a JSON-RPC result. The lab implements a stateless JSON subset of Streamable HTTP without sessions or SSE.

![Initialization establishes the protocol version and supported capabilities.](images/app-a6.png)

*Initialization establishes the protocol version and supported capabilities.*

Select **Inventory**. Check that the response carries the same id as the request. The text in content contains the serialized tool result.

![Lambda returns the current stock for K42.](images/app-a7.png)

*Lambda returns the current stock for K42.*

Now select **Forecast**. The SKU stays the same but the tool and backend change. The seven-day estimate uses arithmetic in the container.

![Fargate returns a projected demand of 21.](images/app-a8.png)

*Fargate returns a projected demand of 21.*

Select **Invalid input**. Compare the empty arguments object with the required SKU. Fix the input before retrying.

![The server rejects the missing field with code −32602.](images/app-a9.png)

*The server rejects the missing field with code −32602.*

Under **Security**, compare Viewer and Planner. This implementation deliberately uses the same error code for invalid arguments and unavailable tools. Inspect the caller and the message to tell them apart.

![The HTTP status alone cannot establish whether a tool ran.](images/app-a10.png)

*The HTTP status alone cannot establish whether a tool ran.*

Open **Report jobs**. Match the job ID to the suffix after JOB#. The thread can finish before the first poll. If the task stops mid-job, the entry can remain queued. For durable processing, use a queue and an idempotent worker.

![The report recommends 13 units and creates no purchase order.](images/app-a11.png)

*The report recommends 13 units and creates no purchase order.*

Open **Performance** and compare one and three workers. With three workers we saw 21.82 requests/s through Lambda and 28.85 through the container path. The latter also goes through Lambda and the ALB. With 18 samples, nearest-rank p95 is the maximum. Repeat with more observations before choosing a runtime.

![Compare full request paths under the same load.](images/app-a12.png)

*Compare full request paths under the same load.*

### 10. Clean up

After downloading your report, open **CloudFormation → Stacks**, select only the stack you created, choose **Delete** and confirm normal deletion. Keep the execution roles in place until the network interfaces are released.

![Deletion runs in stages. Wait for the stack itself to show DELETE_COMPLETE.](images/infra-cleanup-44.png)

*Deletion runs in stages. Wait for the stack itself to show DELETE_COMPLETE.*

In **S3 → Buckets**, open the temporary bucket, select stockpilot.json and delete that object. Return to Buckets and delete the empty bucket by confirming its name. Check both results in the same shell. Expect DELETE_COMPLETE and zero. If deletion fails, open Events and resolve the reported dependency before retrying.

```bash
echo "$STACK $BUCKET"
aws cloudformation list-stacks --query "StackSummaries[?StackName=='$STACK'].[StackName,StackStatus]" --output table
aws s3api list-buckets --query "length(Buckets[?Name=='$BUCKET'])"
```

## Exam tips · AIP-C01

- **Discovery** describes available tools. Authorization still runs on each call. Hiding a button cannot enforce access.
- **Streaming** delivers text progressively. A job ID lets a client retrieve work later. StockPilot uses both patterns for different reasons.
- **Amazon Bedrock AgentCore Gateway** is an option when a team wants a managed MCP entry point across tools. Here we own protocol handling, routing and validation. API Gateway handles HTTP and JWT validation.

## Summary

With eight keyboards on hand and 21 projected sales, the team needs **13 more keyboards**. There are already enough mice to cover demand.

StockPilot illustrates two design choices. The MCP servers enforce which data and operations each role can access. Keeping the replenishment calculation in code gives the team a way to check the recommendation even when the model misreads the sign of the balance.

[Code](code/README.md) · [MCP](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) · [Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/tool-use.html) · [AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html) · [Fargate](https://aws.amazon.com/fargate/pricing/) · [ELB](https://aws.amazon.com/elasticloadbalancing/pricing/) · [IPv4](https://aws.amazon.com/vpc/pricing/)
