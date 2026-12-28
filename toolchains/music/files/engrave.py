"""engrave: a score file as PDF (and PNG or SVG pages) - the toolchain music.

    engrave INPUT [-o OUTPUT.pdf] [--png] [--svg] [--dpi N] [--scale N]

INPUT by its extension:
  .ly .ily                         LilyPond (x86_64 only: LilyPond publishes no Linux build for aarch64)
  .musicxml .xml .mxl .mei .abc    Verovio: SVG pages, made into a PDF by svglib/reportlab (both architectures)
  .krn .pae
  .mid .midi                       read by music21 (quantised), then as MusicXML by Verovio

OUTPUT defaults to INPUT's name with .pdf. --png writes OUTPUT-1.png, OUTPUT-2.png ... beside it (a picture of each page
to look at), --svg the SVG pages (Verovio). Prints each file it wrote. Nothing is fetched from the network.
"""
# (A name in braces is written with spaces, { name }: the recipe's write step fills in names in braces.)

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

VEROVIO = (".musicxml", ".xml", ".mxl", ".mei", ".abc", ".krn", ".pae")
LILYPOND = (".ly", ".ily")
MIDI = (".mid", ".midi")
HERE = Path(__file__).resolve().parent.parent  # the toolchain's prefix


def fail(text):
    print(f"engrave: { text }", file=sys.stderr)
    sys.exit(2)


def lilypond(source, output, png, dpi):
    program = HERE / "lilypond" / "bin" / "lilypond"
    if not program.is_file():
        fail(f"{source.name} is LilyPond, and LilyPond is in this toolchain only on x86_64 (upstream publishes no Linux "
             "build for aarch64). Write MusicXML instead - music21: score.write('musicxml', fp='score.musicxml') - "
             "and run: engrave score.musicxml")
    stem = output.with_suffix("")
    formats = "pdf,png" if png else "pdf"
    command = [str(program), f"--formats={ formats }", "-dno-point-and-click", f"-dresolution={ dpi }",
               "-o", str(stem), str(source)]
    result = subprocess.run(command)
    if result.returncode != 0:
        fail(f"lilypond failed (exit {result.returncode}); its messages are above")
    written = [stem.with_suffix(".pdf")]
    if png:
        written += sorted(stem.parent.glob(f"{stem.name}*.png"))
    return written


SVG = "http://www.w3.org/2000/svg"
SMUFL = ("Leipzig", "Bravura", "Gootville", "Leland", "Petaluma")  # Verovio's music fonts (their glyphs are in data/)
STYLES = {("normal", "normal"): "Times-Roman", ("italic", "normal"): "Times-Italic",
          ("normal", "bold"): "Times-Bold", ("italic", "bold"): "Times-BoldItalic"}


def size_of(value):
    try:
        return float(str(value).replace("px", ""))
    except ValueError:
        return 0.0


class Glyphs:
    """The outlines and advance widths of a SMuFL font of Verovio (data/FONT/XXXX.xml, data/FONT.xml)."""

    def __init__(self):
        import verovio
        import xml.etree.ElementTree as ET
        self.data, self.ET, self.fonts = Path(verovio.__file__).resolve().parent / "data", ET, {}

    def font(self, family):
        if family not in self.fonts:
            boxes = self.ET.parse(self.data / f"{ family }.xml").getroot()
            self.fonts[family] = (float(boxes.get("units-per-em", "1000")),
                                  {g.get("c"): float(g.get("h-a-x", g.get("w", "0"))) for g in boxes.iter("g")})
        return self.fonts[family]

    def advance(self, family, char, size):
        units, widths = self.font(family)
        return widths.get(f"{ord(char):04X}", units / 2) * size / units

    def path(self, family, char):
        found = self.data / family / f"{ord(char):04X}.xml"
        if not found.is_file():
            return None
        element = self.ET.parse(found).getroot()
        return next(element.iter("path"), None)


def flattened(svg, glyphs=None, width_of=None):
    """Verovio's SVG with each <text> made into <text> pieces svglib draws right, and each glyph of a music font into
    its outline. Verovio sets the size on the inner <tspan>s (the <text> has font-size 0, from which svglib measures
    how far the next piece goes) and writes the note of a tempo mark (♩ = 120) as a character of its music font, which
    no font of the PDF has."""
    import xml.etree.ElementTree as ET
    if width_of is None:
        from reportlab.pdfbase.pdfmetrics import stringWidth as width_of
    ET.register_namespace("", SVG)
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    root = ET.fromstring(svg)
    glyphs = glyphs or Glyphs()
    parents = {child: parent for parent in root.iter() for child in parent}
    tag = f"{{{SVG}}}"

    def inherited(element, name, default):
        while element is not None:
            if element.get(name):
                return element.get(name)
            element = parents.get(element)
        return default

    for text in list(root.iter(tag + "text")):
        lines, pieces = [], []
        x, y = size_of(text.get("x", "0")), size_of(text.get("y", "0"))
        anchor = text.get("text-anchor", "start")

        def walk(element):
            nonlocal x, y, anchor, pieces
            if element is not text and (element.get("x") or element.get("y")):
                if pieces:
                    lines.append((x, y, anchor, pieces))
                    pieces = []
                x, y = size_of(element.get("x", x)), size_of(element.get("y", y))
                anchor = element.get("text-anchor", anchor)
            if element.text and not (element.text.isspace() and "\n" in element.text):
                pieces.append((element, element.text))
            for child in element:
                if child.tag in (tag + "tspan", tag + "text"):
                    walk(child)
                if child.tail and not (child.tail.isspace() and "\n" in child.tail):
                    pieces.append((element, child.tail))

        walk(text)
        if pieces:
            lines.append((x, y, anchor, pieces))
        group = ET.Element(tag + "g")
        for line_x, line_y, line_anchor, line in lines:
            measured = []
            for element, content in line:
                size = size_of(inherited(element, "font-size", "0"))
                family = inherited(element, "font-family", "Times").split(",")[0].strip().strip("'\"")
                style = (inherited(element, "font-style", "normal"), inherited(element, "font-weight", "normal"))
                font = STYLES.get(("italic" if style[0] == "italic" else "normal",
                                   "bold" if style[1] in ("bold", "700", "800", "900") else "normal"))
                if family in SMUFL:
                    width = sum(glyphs.advance(family, char, size) for char in content)
                else:
                    width = width_of(content, font, size)
                measured.append((element, content, size, family, font, width))
            total = sum(item[-1] for item in measured)
            cursor = line_x - {"middle": total / 2, "end": total}.get(line_anchor, 0)
            for element, content, size, family, font, width in measured:
                fill = inherited(element, "fill", "#000000")
                if family in SMUFL:
                    for char in content:
                        outline = glyphs.path(family, char)
                        if outline is not None:
                            units = glyphs.font(family)[0]
                            holder = ET.SubElement(group, tag + "g", {
                                "transform": f"translate({cursor:.1f}, {line_y:.1f}) scale({size / units:.5f})",
                                "fill": fill})
                            ET.SubElement(holder, tag + "path", {"transform": outline.get("transform", ""),
                                                                 "d": outline.get("d", "")})
                        cursor += glyphs.advance(family, char, size)
                    continue
                piece = ET.SubElement(group, tag + "text", {"x": f"{cursor:.1f}", "y": f"{line_y:.1f}",
                                                            "font-size": f"{size:g}px", "fill": fill,
                                                            "font-family": "Times",
                                                            "font-style": "italic" if "Italic" in font else "normal",
                                                            "font-weight": "bold" if "Bold" in font else "normal"})
                piece.text = content
                cursor += width
        parent = parents[text]
        parent[list(parent).index(text)] = group
    return ET.tostring(root, encoding="unicode")


def verovio_pages(source, scale):
    import verovio
    verovio.enableLog(verovio.LOG_ERROR)
    toolkit = verovio.toolkit()
    toolkit.setOptions({"scale": scale, "pageWidth": 2100, "pageHeight": 2970, "pageMarginLeft": 100,
                        "pageMarginRight": 100, "pageMarginTop": 100, "pageMarginBottom": 100, "footer": "none",
                        "adjustPageHeight": False})
    if source.suffix.lower() == ".mxl":
        ok = toolkit.loadZipDataBuffer(source.read_bytes())
    else:
        ok = toolkit.loadFile(str(source))
    if not ok or toolkit.getPageCount() < 1:
        fail(f"Verovio could not read { source }")
    return [toolkit.renderToSVG(page) for page in range(1, toolkit.getPageCount() + 1)]


def pdf_of(pages, output, work):
    from reportlab.graphics import renderPDF
    from reportlab.pdfgen import canvas
    from svglib.svglib import svg2rlg
    pdf = canvas.Canvas(str(output))
    for number, svg in enumerate(pages, 1):
        path = Path(work) / f"page-{ number }.svg"
        path.write_text(flattened(svg), encoding="utf-8")
        drawing = svg2rlg(str(path))
        if drawing is None:
            fail(f"page { number }: svglib could not read Verovio's SVG")
        pdf.setPageSize((drawing.width, drawing.height))
        renderPDF.draw(drawing, pdf, 0, 0)
        pdf.showPage()
    pdf.save()


def png_of(pdf, dpi):
    import pypdfium2
    written = []
    document = pypdfium2.PdfDocument(str(pdf))
    try:
        for number in range(len(document)):
            image = document[number].render(scale=dpi / 72).to_pil()
            path = pdf.with_name(f"{pdf.stem}-{number + 1}.png")
            image.save(path)
            written.append(path)
    finally:
        document.close()
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(prog="engrave", description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("-o", "--output", type=Path, help="the PDF to write (default: INPUT with .pdf)")
    parser.add_argument("--png", action="store_true", help="also a PNG of each page")
    parser.add_argument("--svg", action="store_true", help="also the SVG of each page (Verovio's inputs)")
    parser.add_argument("--dpi", type=int, default=110, help="PNG resolution (default 110)")
    parser.add_argument("--scale", type=int, default=45, help="Verovio's scale in percent (default 45)")
    opts = parser.parse_args(argv)
    source = opts.input
    if not source.is_file():
        fail(f"{ source }: no such file")
    output = (opts.output or source.with_suffix(".pdf")).resolve()
    if output.suffix.lower() != ".pdf":
        fail(f"{ output }: the output is a .pdf (PNG pages come with --png)")
    output.parent.mkdir(parents=True, exist_ok=True)
    kind = source.suffix.lower()
    if kind in LILYPOND:
        written = lilypond(source, output, opts.png, opts.dpi)
    elif kind in VEROVIO + MIDI:
        with tempfile.TemporaryDirectory(prefix="engrave-") as work:
            if kind in MIDI:
                import music21
                score = music21.converter.parse(str(source), quantizePost=True)
                source = Path(score.write("musicxml", fp=os.path.join(work, source.stem + ".musicxml")))
            pages = verovio_pages(source, opts.scale)
            pdf_of(pages, output, work)
            written = [output]
            if opts.svg:
                for number, svg in enumerate(pages, 1):
                    path = output.with_name(f"{output.stem}-{ number }.svg")
                    path.write_text(svg, encoding="utf-8")
                    written.append(path)
        if opts.png:
            written += png_of(output, opts.dpi)
    else:
        fail(f"{source.name}: not a score this knows ({', '.join(LILYPOND + VEROVIO + MIDI)})")
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
