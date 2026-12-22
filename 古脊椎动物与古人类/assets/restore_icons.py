import base64, os, re
p = os.path.join(os.path.dirname(__file__), 'icons.b64.md')
s = open(p, encoding='utf-8').read()
for k, v in re.findall(r'## (icon\.\w+)\n\n```b64\n(.*?)\n```', s, re.S):
    open(os.path.join(os.path.dirname(__file__), k), 'wb').write(base64.b64decode(v))
    print('restored', k)
