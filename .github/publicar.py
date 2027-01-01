#!/usr/bin/env python3
"""Esteira da Doug App House. Roda no GitHub Actions, nunca na conversa.
  conferir : junta os pedaços, confere tamanho, SHA-256, assinatura, versão e tag. Não publica nada.
  publicar : só roda depois que o Douglas aprova no celular. Confere tudo de novo, cria a Release,
             baixa de volta para conferir e só então avisa os apps instalados (apps/<id>.json).
O pedido fica em fila/<tag>.json na main; os arquivos, em pedaços, no ramo fila/<tag>."""
import base64, hashlib, json, os, pathlib, re, subprocess, sys, tempfile, time, urllib.parse, urllib.request
RAIZ=pathlib.Path(os.environ.get('GITHUB_WORKSPACE','.')).resolve()
REPO=os.environ['GITHUB_REPOSITORY']
BASE=os.environ.get('BASE_BAIXAR','https://github.com')
AQUI=pathlib.Path(__file__).resolve().parent
def falha(t):
    print(f'::error::{t}'); resumo(f'\n**Parou:** {t}\n'); sys.exit(1)
def resumo(t):
    p=os.environ.get('GITHUB_STEP_SUMMARY')
    if p: open(p,'a',encoding='utf-8').write(t)
def run(*c,ok=False,**k):
    r=subprocess.run([str(x) for x in c],capture_output=True,text=True,**k)
    if r.returncode and not ok: falha(f'{c[0]} {c[1]}: {(r.stderr or r.stdout).strip()[-600:]}')
    return r
def git(*c,**k): return run('git','-C',RAIZ,*c,**k)
def pedido():
    mud=[x for x in git('show','--name-only','--diff-filter=AM','--format=','HEAD','--','fila').stdout.split() if re.fullmatch(r'fila/[a-z0-9.-]+\.json',x)]
    if len(mud)!=1: falha(f'esperava 1 pedido novo em fila/ e achei {len(mud)}')
    p=json.loads((RAIZ/mud[0]).read_text('utf-8')); tag=p['tag']
    if not re.fullmatch(r'[a-z0-9][a-z0-9.-]*',tag): falha(f'tag "{tag}": só minúsculas, números, ponto e hífen')
    if mud[0]!=f'fila/{tag}.json': falha('o nome do pedido não bate com a tag')
    if p['repo']!=REPO: falha(f"pedido feito para {p['repo']}, mas este é o {REPO}")
    if not p['arquivos']: falha('pedido sem arquivos')
    return p
def juntar(p,dest):
    """Remonta os arquivos a partir do commit exato anotado no pedido e confere cada um."""
    git('fetch','-q','--depth=1','origin',p['commit'])
    nomes=set()
    for a in p['arquivos']:
        n=a['nome']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*',n) or n in nomes: falha(f'nome de arquivo inválido ou repetido: {n}')
        if re.search(r'\.(jks|keystore|pem|p12|pfx|key)$',n,re.I): falha(f'{n} parece chave de assinatura: nunca publicar')
        nomes.add(n); h=hashlib.sha256(); t=0
        with open(dest/n,'wb') as f:
            for i in range(a['partes']):
                pr=subprocess.run(['git','-C',str(RAIZ),'cat-file','blob',f"{p['commit']}:partes/{n}.{i:03d}"],capture_output=True)
                if pr.returncode: falha(f'{n}: falta o pedaço {i+1} de {a["partes"]}')
                f.write(pr.stdout); h.update(pr.stdout); t+=len(pr.stdout)
        if t!=a['tamanho'] or h.hexdigest()!=a['sha256']: falha(f'{n}: chegou diferente do original')
def assinatura(i,m):
    """Mesma conta que o app instalado faz, com a chave pública fixada em chaves.json."""
    ch=json.loads((AQUI/'chaves.json').read_text('utf-8')).get(i)
    if not ch: falha(f'{i}: app sem chave pública em .github/chaves.json')
    texto=f"DougAppHouse|{i}|{m['versao']}|{m['vc']}|{m['url']}|{m['sha256']}|{m['tamanho']}".encode()
    with tempfile.TemporaryDirectory() as d:
        d=pathlib.Path(d); (d/'t').write_bytes(texto); (d/'s').write_bytes(base64.b64decode(m['assinatura']))
        (d/'k').write_text('-----BEGIN PUBLIC KEY-----\n'+'\n'.join(re.findall('.{1,64}',ch['chave']))+'\n-----END PUBLIC KEY-----\n')
        c=['openssl','pkeyutl','-verify','-pubin','-inkey',d/'k','-rawin','-in',d/'t','-sigfile',d/'s'] if ch['tipo']=='ed25519' else ['openssl','dgst','-sha256','-verify',d/'k','-signature',d/'s',d/'t']
        if run(*c,ok=True).returncode: falha(f"{i} {m['versao']}: assinatura não confere")
def publicado(i):
    f=RAIZ/'apps'/f'{i}.json'
    return json.loads(f.read_text('utf-8')) if f.exists() else None
def trava():
    """Sem revisor obrigatório no ambiente, o GitHub publicaria direto. Aqui para antes."""
    r=run('gh','api',f'repos/{REPO}/environments/publicar',ok=True)
    try: regras=json.loads(r.stdout).get('protection_rules',[]) if r.returncode==0 else []
    except ValueError: regras=[]
    if not any(x.get('type')=='required_reviewers' and x.get('reviewers') for x in regras):
        falha('o ambiente "publicar" está sem revisor obrigatório (Settings › Environments › publicar › Required reviewers). Nada foi publicado.')
def conferir(p,dest):
    trava()
    juntar(p,dest); arq={a['nome']:a for a in p['arquivos']}; pre=f"https://github.com/{REPO}/releases/download/{p['tag']}/"
    if run('gh','release','view',p['tag'],'--repo',REPO,ok=True).returncode==0: falha(f"a Release {p['tag']} já existe")
    for i,m in p.get('avisos',{}).items():
        if not re.fullmatch(r'[a-z0-9-]+',i): falha(f'id inválido: {i}')
        n=m['url'].removeprefix(pre); a=arq.get(n)
        if not a: falha(f'{i}: o endereço do aviso não aponta para um arquivo deste pedido')
        if (a['sha256'],a['tamanho'])!=(m['sha256'],m['tamanho']): falha(f'{i}: o aviso é de outro arquivo')
        v=publicado(i)
        if v and v['vc']>=m['vc']: falha(f"{i}: já está publicada a {v['versao']}; esta é a {m['versao']}")
        assinatura(i,m)
    # Doug Remote: os aplicativos leem o aviso de dentro da Release mais recente; sem ele, ou com versão menor, ninguém mais atualizaria
    obr={'doug-remote-atualizacoes':'atualizacao.json','doug-remote-celular':'atualizacao-celular.json'}.get(REPO.split('/')[1])
    if obr:
        if obr not in arq: falha(f'falta o {obr}: sem ele os aplicativos instalados deixam de achar atualização')
        m=json.loads((dest/obr).read_text('utf-8')); a=arq.get(urllib.parse.unquote(m['url'].removeprefix(pre)))
        if not a or (a['sha256'],a['tamanho'])!=(m['sha256'],m['tamanho']): falha(f'{obr}: não corresponde aos arquivos deste pedido')
        if p['tag']!='v'+m['versao']: falha(f"a tag {p['tag']} não bate com a versão {m['versao']}")
        r=run('gh','release','view','--repo',REPO,'--json','tagName',ok=True); num=lambda t:tuple(int(x) for x in re.findall(r'\d+',t))
        if r.returncode: falha('não consegui ver qual é a versão publicada hoje')
        atual=json.loads(r.stdout)['tagName']
        if num(p['tag'])<=num(atual): falha(f"a publicada hoje é a {atual}; esta é a {p['tag']}")
def mostrar(p):
    t=f"# {p['titulo']}\n\n{p['texto']}\n\n| Arquivo | Tamanho |\n|---|---|\n"
    t+=''.join(f"| {a['nome']} | {a['tamanho']/1048576:.1f} MB |\n" for a in p['arquivos'])
    if p.get('avisos'): t+='\nVão se atualizar sozinhos: '+', '.join(f"**{i} {m['versao']}**" for i,m in p['avisos'].items())+'\n'
    resumo(t+'\nArquivos, assinatura e versão conferidos.\n')
def tamanho(u):
    with urllib.request.urlopen(u,timeout=120) as r: return int(r.headers['Content-Length'])
def leiame(nomes):
    t='# Doug App House\n\nAplicativos prontos para baixar. Depois de instalados, eles se atualizam sozinhos.\n\n| Aplicativo | Para | Versão | Baixar |\n|---|---|---|---|\n'
    for i,(n,para,d) in nomes.items():
        m=publicado(i)
        if m: t+=f"| **{n}**<br>{d} | {para} | {m['versao']} | [Baixar]({m['url']}) ({max(1,round(m['tamanho']/1048576))} MB) |\n"
    m=publicado('play-pc'); velho=(RAIZ/'README.md').read_text('utf-8').splitlines() if (RAIZ/'README.md').exists() else []
    if m:
        u=f"{m['url'].rsplit('/',1)[0]}/DougPlay-PC-{m['versao']}-portatil.zip"
        try: n=tamanho(u.replace('https://github.com',BASE))
        except Exception as e:   # sem resposta: mantém a linha que já estava na página
            print(f'::warning::zip completo do Doug Play para PC não respondeu: {e}'); t+=''.join(l+'\n' for l in velho if l.startswith('| **Doug Play para PC**'))
        else: t+=f"| **Doug Play para PC**<br>Vídeos, músicas, TV e arquivos | Windows | {m['versao']} | [Baixar]({u}) ({round(n/1048576)} MB) |\n"
    if not publicado('remote-pc'): t+='| **Doug Remote**<br>Acesso remoto | Android e Windows | | [Celular](https://github.com/kdouglasrochab/doug-remote-celular/releases/latest) · [Windows](https://github.com/kdouglasrochab/doug-remote-atualizacoes/releases/latest) |\n'
    (RAIZ/'README.md').write_text(t+'\nSuporte: kdouglasgomes@gmail.com\n','utf-8')
def publicar(p,dest):
    run('gh','release','create',p['tag'],*[dest/a['nome'] for a in p['arquivos']],'--repo',REPO,'--target','main','--title',p['titulo'],'--notes',p['texto'])
    for a in p['arquivos']:
        u=f"{BASE}/{REPO}/releases/download/{p['tag']}/{a['nome']}"
        for t in range(6):
            h=hashlib.sha256()
            try:
                with urllib.request.urlopen(u,timeout=300) as r:
                    while (b:=r.read(1<<20)): h.update(b)
                if h.hexdigest()==a['sha256']: break
            except Exception as e: print(a['nome'],e)
            time.sleep(float(os.environ.get('ESPERA','5'))*(t+1))
        else: falha(f"{a['nome']}: a Release foi criada, mas o arquivo baixado não confere. Nenhum app foi avisado.")
    git('config','user.name','Doug App House'); git('config','user.email','kdouglasgomes@gmail.com')
    for t in range(5):   # outra versão pode ter sido publicada no meio: refaz em cima da main mais nova
        git('fetch','-q','origin','main'); git('checkout','-q','-B','main','FETCH_HEAD')
        for i,m in p.get('avisos',{}).items():
            v=publicado(i)
            if v and v['vc']>=m['vc']: print(f'::warning::{i}: uma versão igual ou mais nova já foi avisada'); continue
            (RAIZ/'apps').mkdir(exist_ok=True); (RAIZ/'apps'/f'{i}.json').write_text(json.dumps(m,ensure_ascii=False,indent=1)+'\n','utf-8')
        if p.get('avisos') and p.get('nomes'): leiame(p['nomes'])
        git('rm','-q','--ignore-unmatch',f"fila/{p['tag']}.json"); git('add','-A','--',*[x for x in ('README.md','apps') if (RAIZ/x).exists()])
        git('commit','-q','-m',f"Publicado: {p['titulo']}")
        if git('push','-q','origin','main',ok=True).returncode==0: break
    else: falha('a Release foi criada, mas não consegui avisar os apps. Avise o Claude para ele enviar só o aviso.')
    git('push','-q','origin','--delete',p['ramo'],ok=True)   # os pedaços não servem mais
    resumo(f"# {p['titulo']}: publicado\n\n[Abrir a Release](https://github.com/{REPO}/releases/tag/{p['tag']}). Os aplicativos instalados se atualizam em até 6 horas.\n")
if __name__=='__main__':
    p=pedido()
    with tempfile.TemporaryDirectory() as d:
        d=pathlib.Path(d); conferir(p,d)
        if sys.argv[1]=='publicar': publicar(p,d)
        else: mostrar(p)
