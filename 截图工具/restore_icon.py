import base64, re, pathlib
p = pathlib.Path(__file__).parent
s = (p / "app.ico.b64.md").read_text(encoding="utf-8")
m = re.search(r"```b64\n(.*?)\n```", s, re.S)
if not m:
    raise SystemExit("未找到 Base64 数据")
(p / "app.ico").write_bytes(base64.b64decode(m.group(1)))
print("restored app.ico")
