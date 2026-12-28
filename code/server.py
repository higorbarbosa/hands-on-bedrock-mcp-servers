"""Stateless JSON-only MCP over Streamable HTTP. Shared by Lambda and ECS."""
import json, os, time, uuid, threading, urllib.request, base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import boto3

table = boto3.resource("dynamodb").Table(os.environ["TABLE"])
VERSION = "2025-06-18"
quick = {"get_product":"Product name and SKU", "check_inventory":"Stock on hand in units",
         "get_product_price":"Unit price in USD", "get_order_status":"Look up an order by order ID"}
deep = {"check_inventory":"Stock on hand in units", "analyze_sales":"Units sold over the past seven days",
        "forecast_demand":"Project next week's sales from the previous week",
        "generate_restock_report":"Start a restock calculation for one SKU",
        "get_job_status":"Read a restock job by job ID"}
def get(key):
    return table.get_item(Key={"pk":key},ConsistentRead=True).get("Item")
def spec(name,desc):
    key = {"get_job_status":"job","get_order_status":"order"}.get(name,"sku")
    return dict(name=name,description=desc,inputSchema=dict(type="object",required=[key],
        properties={key:dict(type="string",description=key+" identifier")},additionalProperties=False))
def finish(job,shortage):
    # One thread per synthetic report. This is not a durable queue.
    db=boto3.resource("dynamodb").Table(os.environ["TABLE"])
    db.put_item(Item=dict(pk=job,state="DONE",units=shortage))
def call(name,args,manager):
    if name=="get_order_status":
        o=get("ORDER#"+args["order"])
        return {"status":o["status"]} if o else None
    if name=="get_job_status":
        if not manager: raise PermissionError
        return get("JOB#"+args["job"])
    sku=args["sku"]
    item=get("SKU#"+sku)
    if not item:return None
    stock=int(item["stock"])
    week=sum(map(int,item["sales"]))
    if name=="generate_restock_report":
        if not manager:raise PermissionError
        job=uuid.uuid4().hex
        table.put_item(Item={"pk":"JOB#"+job,"state":"QUEUED","sku":sku})
        threading.Thread(target=finish,args=("JOB#"+job,max(0,week-stock))).start()
        return {"job":job,"state":"QUEUED"}
    return {"get_product":{"sku":sku,"name":item["name"]},"check_inventory":{"sku":sku,"stock":stock},
        "get_product_price":{"usd":float(item["price"])},"analyze_sales":{"units":week},
        "forecast_demand":{"sku":sku,"next7days":week},"get_supplier":{"supplier":item["supplier"]}}[name]
def rpc(req,backend,manager):
    mid=req.get("id")
    method=req.get("method")
    params=req.get("params",{})
    def reply(data,error=False):
        return {"jsonrpc":"2.0","id":mid,("error" if error else "result"):data}
    if req.get("jsonrpc")!="2.0" or not isinstance(method,str):
        return reply({"code":-32600,"message":"Invalid request"},True)
    if "id" not in req:return None
    if method=="initialize":
        return reply(dict(protocolVersion=VERSION,capabilities={"tools":{"listChanged":False}},
                          serverInfo={"name":"stockpilot-"+backend,"version":"1.0"}))
    if method=="ping":return reply({})
    if not isinstance(params,dict):return reply({"code":-32602,"message":"Invalid params"},True)
    tools=dict(quick if backend=="lambda" else deep)
    if backend=="lambda" and method=="tools/list" and get("FEATURE#supplier"):
        tools["get_supplier"]="Find a supplier by SKU"
    if backend=="lambda" and method=="tools/call" and params.get("name")=="get_supplier" and get("FEATURE#supplier"):
        tools["get_supplier"]="Find a supplier by SKU"
    if not manager:
        for n in ["generate_restock_report","get_job_status"]:tools.pop(n,None)
    if method=="tools/list":return reply({"tools":[spec(k,v) for k,v in tools.items()]})
    if method!="tools/call":return reply({"code":-32601,"message":"Method not found"},True)
    name=params.get("name")
    args=params.get("arguments",{})
    if not isinstance(name,str) or name not in tools:
        return reply({"code":-32602,"message":"Unknown or unauthorized tool"},True)
    key=spec(name,"")["inputSchema"]["required"][0]
    if not isinstance(args,dict) or set(args)!={key} or not isinstance(args[key],str) or not 1<=len(args[key])<=64:
        return reply({"code":-32602,"message":"Expected one "+key},True)
    value=call(name,args,manager)
    print(json.dumps(dict(backend=backend,tool=name,id=mid,found=value is not None)),flush=True)
    return reply({"content":[{"type":"text","text":json.dumps(value or {"error":"Not found"},default=float)}],"isError":value is None})
def handler(e,ctx):
    h=e["headers"]
    def response(status,b=None):
        return {"statusCode":status,"headers":{"content-type":"application/json"},"body":json.dumps(b) if b is not None else ""}
    if h.get("origin"):return response(403)
    if h.get("mcp-protocol-version",VERSION)!=VERSION:return response(400)
    claims=e["requestContext"]["authorizer"]["jwt"]["claims"]
    if claims.get("token_use")!="access":return response(403)
    manager=claims.get("username")=="planner"
    backend=e["rawPath"].split("/")[-1]
    try:
        raw=e.get("body","")
        req=json.loads(base64.b64decode(raw) if e.get("isBase64Encoded") else raw)
        if not isinstance(req,dict):return response(400)
    except ValueError:return response(400)
    if backend=="ecs":
        # Fixed ALB destination. Never forward the caller's token or role headers.
        r=urllib.request.Request("http://"+os.environ["ALB"]+"/mcp",json.dumps(req).encode(),
            {"Content-Type":"application/json","X-Planner":str(int(manager))})
        with urllib.request.urlopen(r,timeout=8) as res:
            result=json.loads(res.read() or b"null")
    else:result=rpc(req,"lambda",manager)
    return response(202 if result is None else 200,result)
class HTTP(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path=="/health" else 405)
        self.end_headers()
    def do_POST(self):
        if self.path!="/mcp" or self.headers.get("Origin"):return self.send_error(403)
        result=rpc(json.loads(self.rfile.read(int(self.headers["Content-Length"]))),"ecs",self.headers.get("X-Planner")=="1")
        self.send_response(202 if result is None else 200)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        if result is not None:self.wfile.write(json.dumps(result).encode())
if __name__=="__main__":ThreadingHTTPServer(("0.0.0.0",8080),HTTP).serve_forever()
