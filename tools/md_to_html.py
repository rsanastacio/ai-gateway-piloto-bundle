"""Converte a matriz (.md) em HTML com CSS embutido e fontes DM Sans/DM Mono por caminho relativo (docs/estilo/fonts).

Fontes em base64 dentro do HTML disparam o secret scanner (falso positivo de aws-access-token).

Uso: <python com markdown> tools/md_to_html.py <entrada.md> <saida.html>
"""
import pathlib
import re
import sys

RAIZ = pathlib.Path(__file__).resolve().parents[1]
FONTES = RAIZ / "docs" / "estilo" / "fonts"

FACES = [("DM Sans", 400, "normal", "dm-sans-regular.ttf"), ("DM Sans", 400, "italic", "dm-sans-italic.ttf"),
         ("DM Sans", 500, "normal", "dm-sans-medium.ttf"), ("DM Sans", 700, "normal", "dm-sans-bold.ttf"),
         ("DM Mono", 400, "normal", "dm-mono-regular.ttf"), ("DM Mono", 500, "normal", "dm-mono-medium.ttf")]

CSS = """
:root { --navy: #1B3139; --lava: #FF3621; --cinza: #F4F6F7; --borda: #DCE0E2; --texto: #1F2A30; }
* { box-sizing: border-box; }
body { margin: 0; font-family: 'DM Sans', system-ui, sans-serif; color: var(--texto); background: #FCFCFC; line-height: 1.5; font-size: 15px; }
header.topo { background: var(--navy); color: #fff; padding: 28px 40px 22px; border-bottom: 4px solid var(--lava); }
header.topo h1 { margin: 0; font-size: 26px; font-weight: 700; }
nav.indice { position: sticky; top: 0; z-index: 5; background: #fff; border-bottom: 1px solid var(--borda); padding: 10px 40px; display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 13.5px; }
nav.indice a { color: var(--navy); text-decoration: none; font-weight: 500; }
nav.indice a:hover { color: var(--lava); }
main { max-width: 1500px; margin: 0 auto; padding: 24px 40px 60px; }
h2 { color: var(--navy); font-size: 21px; margin: 36px 0 12px; padding-bottom: 6px; border-bottom: 2px solid var(--borda); scroll-margin-top: 60px; }
a { color: #D42E1A; }
code { font-family: 'DM Mono', ui-monospace, monospace; font-size: 0.86em; background: var(--cinza); padding: 1px 5px; border-radius: 4px; }
.tabela { overflow-x: auto; margin: 8px 0 18px; border: 1px solid var(--borda); border-radius: 8px; background: #fff; }
table { border-collapse: collapse; width: 100%; font-size: 13.5px; }
th { background: var(--navy); color: #fff; text-align: left; font-weight: 500; padding: 9px 10px; position: sticky; top: 0; }
td { padding: 8px 10px; border-top: 1px solid var(--borda); vertical-align: top; }
tr:nth-child(even) td { background: #FAFBFB; }
tr:hover td { background: #FFF4F2; }
ol { padding-left: 22px; } ol li { margin: 6px 0; }
.st { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 12px; font-weight: 700; white-space: nowrap; margin: 1px 0; }
.st-ok { background: #E3F6EE; color: #00764F; } .st-nv { background: #FFF3DC; color: #8A5A00; } .st-fa { background: #FFE4E0; color: #C21F0E; }
footer { color: #6B7A82; font-size: 12.5px; text-align: center; padding: 20px; }
"""


def fontes_css():
    return "\n".join(f"@font-face {{ font-family: '{familia}'; font-weight: {peso}; font-style: {estilo}; "
                     f"src: url('estilo/fonts/{arq}') format('truetype'); }}" for familia, peso, estilo, arq in FACES)


def selos(html):
    """Resultado como selo colorido (PASSOU / NÃO VALIDADO / FALHOU)."""
    html = re.sub(r"(\d+ )?PASSOU", lambda m: f'<span class="st st-ok">{m.group(0)}</span>', html)
    html = re.sub(r"(\d+ )?N(Ã|A)O[ _]VALIDADO", lambda m: f'<span class="st st-nv">{m.group(0)}</span>', html)
    return re.sub(r"(\d+ )?FALHOU", lambda m: f'<span class="st st-fa">{m.group(0)}</span>', html)


def main(entrada, saida):
    import markdown  # só a conversão precisa; o CSS é reaproveitado por tools/build_resumo.py

    texto = pathlib.Path(entrada).read_text(encoding="utf-8")
    titulo = texto.splitlines()[0].lstrip("# ").strip()
    corpo = markdown.markdown("\n".join(texto.splitlines()[1:]), extensions=["tables", "toc"])
    corpo = re.sub(r"<table>", '<div class="tabela"><table>', corpo).replace("</table>", "</table></div>")
    corpo = re.sub(r'<a href="(https?://[^"]+)"', r'<a href="\1" target="_blank" rel="noopener"', corpo)
    # selo só nas células, não em títulos/links
    corpo = re.sub(r"<td>(.*?)</td>", lambda m: "<td>" + selos(m.group(1)) + "</td>", corpo, flags=re.S)
    secoes = re.findall(r'<h2 id="([^"]+)">(.*?)</h2>', corpo)
    indice = "".join(f'<a href="#{i}">{t}</a>' for i, t in secoes)
    html = f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{titulo}</title><style>{fontes_css()}{CSS}</style></head>
<body><header class="topo"><h1>{titulo}</h1></header>
<nav class="indice">{indice}</nav>
<main>{corpo}</main>
<footer>Gerado por tools/build_matriz.py a partir de tb_resultados_testes e do bundle summary do target.</footer>
</body></html>"""
    pathlib.Path(saida).write_text(html, encoding="utf-8")
    print(saida)


if __name__ == "__main__":
    main(*sys.argv[1:3])
