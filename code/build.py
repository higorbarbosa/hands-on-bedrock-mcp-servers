"""Generate the self-contained CloudFormation template from server.py."""
import json
from pathlib import Path
R={}
def ref(n):return {"Ref":n}
def att(n,k="Arn"):return {"Fn::GetAtt":[n,k]}
def add(n,t,dep=None,**kw):
    R[n]=dict(Type="AWS::"+t,Properties=kw)
    if dep:R[n]["DependsOn"]=dep
    return ref(n)
name=ref("AWS::StackName")
v=add("Network","EC2::VPC",CidrBlock="10.74.0.0/16",EnableDnsSupport=True,EnableDnsHostnames=True)
ig=add("Internet","EC2::InternetGateway")
add("Attach","EC2::VPCGatewayAttachment",VpcId=v,InternetGatewayId=ig)
rt=add("Routes","EC2::RouteTable",VpcId=v)
add("PublicRoute","EC2::Route","Attach",RouteTableId=rt,DestinationCidrBlock="0.0.0.0/0",GatewayId=ig)
subs=[]
for i,n in enumerate(["EastA","EastB"]):
    s=add(n,"EC2::Subnet",VpcId=v,CidrBlock=f"10.74.{i}.0/24",AvailabilityZone={"Fn::Select":[i,{"Fn::GetAZs":""}]})
    add("Bind"+n,"EC2::SubnetRouteTableAssociation",RouteTableId=rt,SubnetId=s)
    subs.append(s)
add("DdbGateway","EC2::VPCEndpoint",ServiceName="com.amazonaws.us-east-1.dynamodb",VpcId=v,RouteTableIds=[rt])
def sg(n,source=None,port=80):
    opt={} if not source else dict(SecurityGroupIngress=[dict(SourceSecurityGroupId=source,IpProtocol="tcp",FromPort=port,ToPort=port)])
    return add(n,"EC2::SecurityGroup",GroupDescription=n,VpcId=v,**opt)
client=sg("ClientSG")
albsg=sg("LoadBalancerSG",client)
tasksg=sg("ContainerSG",albsg,8080)
lb=add("Balancer","ElasticLoadBalancingV2::LoadBalancer",Scheme="internal",Subnets=subs,SecurityGroups=[albsg])
tg=add("Targets","ElasticLoadBalancingV2::TargetGroup",VpcId=v,Port=8080,Protocol="HTTP",TargetType="ip",HealthCheckPath="/health",HealthCheckIntervalSeconds=10,HealthyThresholdCount=2,TargetGroupAttributes=[dict(Key="deregistration_delay.timeout_seconds",Value="10")])
add("Listener","ElasticLoadBalancingV2::Listener",LoadBalancerArn=lb,Port=80,Protocol="HTTP",DefaultActions=[dict(Type="forward",TargetGroupArn=tg)])
db=add("Catalog","DynamoDB::Table",BillingMode="PAY_PER_REQUEST",AttributeDefinitions=[dict(AttributeName="pk",AttributeType="S")],KeySchema=[dict(AttributeName="pk",KeyType="HASH")])
log=add("TaskLogs","Logs::LogGroup",RetentionInDays=1)
add("RouterLogs","Logs::LogGroup",LogGroupName={"Fn::Join":["",["/aws/lambda/",name]]},RetentionInDays=1)
def role(n,svc,actions,managed=[]):
    trust=dict(Version="2012-10-17",Statement=[dict(Effect="Allow",Principal={"Service":svc+".amazonaws.com"},Action="sts:AssumeRole")])
    p=[dict(PolicyName="Catalog",PolicyDocument=dict(Version="2012-10-17",Statement=[dict(Effect="Allow",Action=actions,Resource=att("Catalog"))]))] if actions else []
    add(n,"IAM::Role",AssumeRolePolicyDocument=trust,ManagedPolicyArns=["arn:aws:iam::aws:policy/"+a for a in managed],Policies=p)
    return att(n)
execrole=role("PullAndLog","ecs-tasks",[],["service-role/AmazonECSTaskExecutionRolePolicy"])
taskrole=role("AnalysisAccess","ecs-tasks",["dynamodb:GetItem","dynamodb:PutItem"])
routerrole=role("LookupAccess","lambda",["dynamodb:GetItem"],["service-role/AWSLambdaVPCAccessExecutionRole","AWSXRayDaemonWriteAccess"])
code=Path("code/server.py").read_text()
cluster=add("Cluster","ECS::Cluster",ClusterName=name)
container=dict(Name="analysis",Image="public.ecr.aws/lambda/python:3.13",EntryPoint=["/var/lang/bin/python3.13","-c"],Command=[code],Essential=True,Environment=[dict(Name="TABLE",Value=db)],PortMappings=[dict(ContainerPort=8080)],LogConfiguration=dict(LogDriver="awslogs",Options={"awslogs-group":log,"awslogs-region":"us-east-1","awslogs-stream-prefix":"stock"}))
task=add("Definition","ECS::TaskDefinition",Cpu="256",Memory="512",NetworkMode="awsvpc",RequiresCompatibilities=["FARGATE"],ExecutionRoleArn=execrole,TaskRoleArn=taskrole,ContainerDefinitions=[container])
add("Analysis","ECS::Service",["Listener","PublicRoute","BindEastA","BindEastB"],Cluster=cluster,TaskDefinition=task,DesiredCount=1,LaunchType="FARGATE",DeploymentConfiguration=dict(DeploymentCircuitBreaker=dict(Enable=True,Rollback=False)),NetworkConfiguration=dict(AwsvpcConfiguration=dict(AssignPublicIp="ENABLED",Subnets=subs,SecurityGroups=[tasksg])),LoadBalancers=[dict(ContainerName="analysis",ContainerPort=8080,TargetGroupArn=tg)])
fn=add("Router","Lambda::Function",["RouterLogs","DdbGateway"],FunctionName=name,Runtime="python3.13",Handler="index.handler",Role=routerrole,Timeout=15,MemorySize=512,TracingConfig=dict(Mode="Active"),VpcConfig=dict(SecurityGroupIds=[client],SubnetIds=subs),Environment=dict(Variables=dict(TABLE=db,ALB=att("Balancer","DNSName"))),Code=dict(ZipFile=code))
pool=add("Users","Cognito::UserPool",UserPoolName=name,AdminCreateUserConfig=dict(AllowAdminCreateUserOnly=True))
app=add("Client","Cognito::UserPoolClient",UserPoolId=pool,GenerateSecret=False,ExplicitAuthFlows=["ALLOW_ADMIN_USER_PASSWORD_AUTH","ALLOW_REFRESH_TOKEN_AUTH"],AccessTokenValidity=1)
api=add("Api","ApiGatewayV2::Api",Name=name,ProtocolType="HTTP")
auth=add("Access","ApiGatewayV2::Authorizer",ApiId=api,AuthorizerType="JWT",Name="Cognito",IdentitySource=["$request.header.Authorization"],JwtConfiguration=dict(Audience=[app],Issuer={"Fn::Join":["",["https://cognito-idp.us-east-1.amazonaws.com/",pool]]}))
integration=add("Forward","ApiGatewayV2::Integration",ApiId=api,IntegrationType="AWS_PROXY",IntegrationUri=att("Router"),PayloadFormatVersion="2.0")
for path in ["lambda","ecs"]:
    add(path.title()+"Route","ApiGatewayV2::Route",ApiId=api,RouteKey="POST /"+path,AuthorizationType="JWT",AuthorizerId=auth,Target={"Fn::Join":["",["integrations/",integration]]})
add("Stage","ApiGatewayV2::Stage",ApiId=api,StageName="$default",AutoDeploy=True,DefaultRouteSettings=dict(ThrottlingBurstLimit=20,ThrottlingRateLimit=10))
add("Invoke","Lambda::Permission",FunctionName=fn,Action="lambda:InvokeFunction",Principal="apigateway.amazonaws.com",SourceArn={"Fn::Sub":"arn:aws:execute-api:us-east-1:${AWS::AccountId}:${Api}/*/POST/*"})
outputs=dict(ApiUrl=att("Api","ApiEndpoint"),Table=db,Pool=pool,ClientId=app,LogGroup=log)
Path("stockpilot.json").write_text(json.dumps(dict(AWSTemplateFormatVersion="2010-09-09",Description="StockPilot | Two MCP backends with a common JWT boundary. Use us-east-1.",Resources=R,Outputs={k:dict(Value=v) for k,v in outputs.items()}),indent=2))
