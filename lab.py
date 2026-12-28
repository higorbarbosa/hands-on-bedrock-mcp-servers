"""Run from CloudShell with python3 lab.py STACK COMMAND."""
import sys,json,uuid,secrets,time,urllib.request,urllib.error,statistics,math
from pathlib import Path
import boto3
from concurrent.futures import ThreadPoolExecutor
stack,cmd=sys.argv[1:3]
assert stack.startswith('stockpilot-') and boto3.Session().region_name=='us-east-1'
info=boto3.client('cloudformation').describe_stacks(StackName=stack)['Stacks'][0]
assert info['Description'].startswith('StockPilot') and info['StackStatus'] in ('CREATE_COMPLETE','UPDATE_COMPLETE')
cfg={x['OutputKey']:x['OutputValue'] for x in info['Outputs']}
db=boto3.resource('dynamodb').Table(cfg['Table'])
auth=boto3.client('cognito-idp')
file=Path('results.json')
D=json.loads(file.read_text()) if file.exists() else {}
def login(user):
    # Disposable identities only. No password or token is persisted.
    pw=secrets.token_urlsafe(24)+'zQ4!'
    u=dict(UserPoolId=cfg['Pool'],Username=user)
    try:auth.admin_create_user(**u,TemporaryPassword=pw,MessageAction='SUPPRESS')
    except auth.exceptions.UsernameExistsException:pass
    auth.admin_set_user_password(**u,Password=pw,Permanent=True)
    return auth.admin_initiate_auth(UserPoolId=cfg['Pool'],ClientId=cfg['ClientId'],AuthFlow='ADMIN_USER_PASSWORD_AUTH',
        AuthParameters={'USERNAME':user,'PASSWORD':pw})['AuthenticationResult']['AccessToken']
def rpc(host,method,params=None,token=None,record=True):
    body=dict(jsonrpc='2.0',method=method,params=params or {})
    if not method.startswith('notifications/'):body['id']=uuid.uuid4().hex[:12]
    headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-06-18'}
    if token is None:token=jwt
    if token:headers['Authorization']='Bearer '+token
    req=urllib.request.Request(cfg['ApiUrl']+'/'+host,json.dumps(body).encode(),headers)
    start=time.perf_counter()
    try:
        with urllib.request.urlopen(req,timeout=22) as res:
            status=res.status
            data=json.loads(res.read() or b'{}')
    except urllib.error.HTTPError as e:status=e.code;data={'httpError':status}
    ms=round(1000*(time.perf_counter()-start),2)
    if record:
        print(host,method,status,ms,'ms',data.get('error','') or data.get('httpError',''))
        D.setdefault('trace',[]).append(dict(server=host,request=body,response=data,status=status,ms=ms))
    return status,data,ms
def connect(h,t=None):
    status,d,_=rpc(h,'initialize',dict(protocolVersion='2025-06-18',capabilities={},clientInfo=dict(name='StockPilot',version='1.0')),t)
    assert status==200 and d['result']['protocolVersion']=='2025-06-18',d
    assert rpc(h,'notifications/initialized',token=t)[0]==202
    return discover(h,t)
def discover(h,t=None):
    arr=rpc(h,'tools/list',token=t)[1]['result']['tools']
    print('  ',', '.join(x['name'] for x in arr))
    return arr
def call(h,n,args,record=True):
    status,d,ms=rpc(h,'tools/call',dict(name=n,arguments=args),record=record)
    assert status==200 and 'result' in d,d
    return json.loads(d['result']['content'][0]['text']),ms
if cmd=='seed':
    D={}
    for sku,name,stock,sales,price in [('K42','Travel keyboard',8,[2,3,3,4,2,3,4],49),('M10','Optical mouse',32,[2,1,1,2,1,1,2],19)]:
        db.put_item(Item=dict(pk='SKU#'+sku,name=name,stock=stock,sales=sales,price=price,supplier='Northwind'))
        print(sku,name,'on hand',stock,'sold',sum(sales))
    db.put_item(Item=dict(pk='ORDER#A17',status='SHIPPED'))
    db.delete_item(Key={'pk':'FEATURE#supplier'})
    print('A17 SHIPPED | supplier tool off')
else:
    jwt=login('planner')
    hosts=['lambda','ecs']
    catalog={h:connect(h) for h in hosts}
    if cmd=='discover':
        D['initial']=catalog
        db.put_item(Item={'pk':'FEATURE#supplier'})
        D['catalog']={h:discover(h) for h in hosts}
        for n,args in [('get_product',{'sku':'K42'}),('get_product_price',{'sku':'K42'}),('get_order_status',{'order':'A17'}),('get_supplier',{'sku':'K42'})]:
            print(n,call('lambda',n,args)[0])
    elif cmd=='security':
        tests={}
        for label,t in [('Missing',''),('Invalid','not-a-token')]:
            tests[label]=rpc('lambda','tools/list',token=t)[0]
        viewer=login('viewer')
        assert 'generate_restock_report' not in [v['name'] for v in connect('ecs',viewer)]
        params=dict(name='generate_restock_report',arguments={'sku':'K42'})
        tests['Viewer']=rpc('ecs','tools/call',params,viewer)[1]['error']['code']
        tests['Bad arguments']=rpc('lambda','tools/call',dict(name='check_inventory',arguments={}))[1]['error']['code']
        job=call('ecs',params['name'],params['arguments'])[0]
        for _ in range(10):
            time.sleep(.4)
            result=call('ecs','get_job_status',{'job':job['job']})[0]
            if result.get('state')=='DONE':break
        tests['Planner']=result['state']
        print(tests,result)
        assert list(tests.values())==[401,401,-32602,-32602,'DONE'] and result['units']==13
        D.update(tests=tests,job=job,result=result)
    elif cmd=='benchmark':
        D['bench']=[]
        def probe(h):
            d,ms=call(h,'check_inventory',{'sku':'K42'},False)
            assert d['stock']==8
            return ms
        for h in hosts:
            print(h,'first probe after discovery',probe(h))
        for w in [1,3]:
            for h in hosts:
                t=time.perf_counter()
                with ThreadPoolExecutor(w) as pool:xs=list(pool.map(probe,[h]*24))
                row=dict(server=h,workers=w,mean=round(statistics.mean(xs),1),p95=sorted(xs)[22],rps=round(24/(time.perf_counter()-t),2))
                print(row)
                D['bench'].append(dict(**row,samples=xs))
    elif cmd=='chat':
        br=boto3.client('bedrock-runtime')
        D['chat']=[]
        for sku in ['K42','M10']:
            messages=[]
            for h,name,question in [('lambda','check_inventory',f'Check stock for SKU {sku}.'),('ecs','forecast_demand',f'Forecast next week for SKU {sku}.')]:
                spec=next(x for x in catalog[h] if x['name']==name)
                messages.append(dict(role='user',content=[dict(text=question)]))
                tool=dict(name=name,description=spec['description'],inputSchema={'json':spec['inputSchema']})
                response=br.converse(modelId='amazon.nova-micro-v1:0',messages=messages,
                  toolConfig=dict(tools=[dict(toolSpec=tool)],toolChoice={'any':{}}),inferenceConfig=dict(maxTokens=120,temperature=0))
                msg=response['output']['message']
                use=next(block['toolUse'] for block in msg['content'] if 'toolUse' in block)
                assert use['name']==name and use['input']=={'sku':sku},use
                data=call(h,name,use['input'])[0]
                print(sku,name,data)
                messages.extend([msg,dict(role='user',content=[dict(toolResult=dict(toolUseId=use['toolUseId'],content=[dict(json=data)]))])])
                if h=='lambda':stock=data['stock']
                else:forecast=data['next7days']
                messages=[dict(role='user',content=[dict(text=f'{sku} stock: {stock}')]),dict(role='assistant',content=[dict(text='Stock recorded.')])]
            prompt=f'SKU {sku} has {stock} units, projected demand {forecast} units in seven days. Will we run out? Give the shortage or surplus in one sentence.'
            start=time.perf_counter()
            events=br.converse_stream(modelId='amazon.nova-micro-v1:0',messages=[dict(role='user',content=[dict(text=prompt)])],inferenceConfig=dict(temperature=0,maxTokens=90))['stream']
            answer=''
            for e in events:
                text=e.get('contentBlockDelta',{}).get('delta',{}).get('text','')
                if text and not answer:ttft=round(1000*(time.perf_counter()-start))
                answer+=text
            print(answer,ttft,'ms to first text')
            D['chat'].append(dict(sku=sku,stock=stock,forecast=forecast,answer=answer,ttft=ttft,total=round(1000*(time.perf_counter()-start))))
    else:raise SystemExit('seed | discover | security | benchmark | chat')
file.write_text(json.dumps(D,indent=2))
