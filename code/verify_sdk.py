"""Exercise both endpoints using the official Python MCP client."""
import asyncio,sys,runpy
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
sys.argv.append("sdk")
g=runpy.run_path('lab.py')
async def check():
    for server in ('lambda','ecs'):
        async with httpx.AsyncClient(headers={'Authorization':'Bearer '+g['jwt']}) as client:
            async with streamable_http_client(g['cfg']['ApiUrl']+'/'+server,http_client=client) as (read,write,_):
                async with ClientSession(read,write) as session:
                    hello=await session.initialize()
                    tools=await session.list_tools()
                    result=await session.call_tool('check_inventory',{'sku':'K42'})
                    print(hello.serverInfo.name,hello.protocolVersion,len(tools.tools),result.content[0].text)
                    assert not result.isError
asyncio.run(check())
