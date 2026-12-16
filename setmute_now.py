from upnp_probe import soap
print(soap("SetMute","<Channel>Master</Channel><DesiredMute>1</DesiredMute>")[:200].replace("\n"," "))
import re; print("mute now:", re.findall(r"CurrentMute>(\d)", soap("GetMute","<Channel>Master</Channel>")))
