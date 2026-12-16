import urllib.request
IP="192.168.1.84"
def soap(action, extra=""):
    body=f'''<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{action} xmlns:u="urn:schemas-upnp-org:service:RenderingControl:1"><InstanceID>0</InstanceID>{extra}</u:{action}></s:Body></s:Envelope>'''
    req=urllib.request.Request(f"http://{IP}:9197/upnp/control/RenderingControl1",data=body.encode(),
        headers={"Content-Type":'text/xml; charset="utf-8"',"SOAPAction":f'"urn:schemas-upnp-org:service:RenderingControl:1#{action}"'})
    try:
        return urllib.request.urlopen(req,timeout=4).read().decode()
    except Exception as e:
        return f"ERR {type(e).__name__}: {e}"
print("GetVolume:", soap("GetVolume","<Channel>Master</Channel>")[:400])
print("GetMute:  ", soap("GetMute","<Channel>Master</Channel>")[:400])
