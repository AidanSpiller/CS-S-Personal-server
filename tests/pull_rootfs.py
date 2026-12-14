import json,urllib.request,sys,os,hashlib
repo,tag,out='library/debian',sys.argv[1],sys.argv[2]
tok=json.load(urllib.request.urlopen(f'https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull'))['token']
def get(p,acc):
    r=urllib.request.Request(f'https://registry-1.docker.io/v2/{repo}/{p}',headers={'Authorization':'Bearer '+tok,'Accept':acc}); return urllib.request.urlopen(r).read()
idx=json.loads(get('manifests/'+tag,'application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json'))
m=[x for x in idx['manifests'] if x['platform']['architecture']=='amd64'][0]
man=json.loads(get('manifests/'+m['digest'],'application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json'))
l=man['layers'][0]; b=get('blobs/'+l['digest'],'*/*')
assert 'sha256:'+hashlib.sha256(b).hexdigest()==l['digest']
open(out,'wb').write(b); print(out,len(b))
