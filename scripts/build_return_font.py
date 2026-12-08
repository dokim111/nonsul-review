"""Rebuild the OFL typeface for student PDFs. Requires fonttools, not used at runtime."""

import argparse
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

RANGES = (
    (0x20, 0x052F),
    (0x1100, 0x11FF),
    (0x2000, 0x2BFF),
    (0x3000, 0x31FF),
    (0xA960, 0xA97F),
    (0xAC00, 0xD7FF),
    (0xF900, 0xFAFF),
    (0xFE10, 0xFE6F),
    (0xFF00, 0xFFEF),
    (0x1D400, 0x1D7FF),
)


def build(korean, math, out):
    fonts = [TTFont(korean, fontNumber=1), TTFont(math)]
    assert all(f["head"].unitsPerEm == 1000 and f["OS/2"].fsType == 0 for f in fonts)
    sources = [f.getBestCmap() for f in fonts]
    sets = [f.getGlyphSet() for f in fonts]
    metrics, outlines, cmap = {}, {}, {}
    for code in [0, *(c for lo, hi in RANGES for c in range(lo, hi + 1))]:
        if code == 0:
            i, original, name = 0, ".notdef", ".notdef"
        else:
            i = next((n for n, source in enumerate(sources) if code in source), None)
            if i is None:
                continue
            original, name = sources[i][code], f"u{code:X}"
            cmap[code] = name
        record = DecomposingRecordingPen(sets[i])
        sets[i][original].draw(record)
        pen = TTGlyphPen(None)
        record.replay(Cu2QuPen(pen, max_err=1, reverse_direction=(i == 0)))
        outlines[name] = pen.glyph()
        metrics[name] = fonts[i]["hmtx"][original]
    dst = FontBuilder(1000, isTTF=True)
    dst.setupGlyphOrder(list(outlines))
    dst.setupCharacterMap(cmap)
    dst.setupGlyf(outlines)
    dst.setupHorizontalMetrics(metrics)
    dst.setupHorizontalHeader(ascent=1160, descent=-300)
    copyright_notice = " / ".join(f["name"].getDebugName(0) for f in fonts)
    dst.setupNameTable(
        {
            "familyName": "Grading Desk Sans",
            "styleName": "Regular",
            "psName": "GradingDeskSans-Regular",
            "fullName": "Grading Desk Sans Regular",
            "uniqueFontIdentifier": "GradingDeskSans-Regular-1.0",
            "version": "Version 1.0",
            "copyright": copyright_notice,
            "licenseDescription": "SIL Open Font License 1.1",
            "licenseInfoURL": "https://openfontlicense.org/open-font-license-official-text/",
        }
    )
    dst.setupOS2(
        sTypoAscender=1160, sTypoDescender=-300, usWinAscent=1160, usWinDescent=300, fsType=0
    )
    dst.setupPost()
    dst.setupMaxp()
    dst.font.recalcTimestamp = False
    dst.font["head"].created = dst.font["head"].modified = 3800000000
    dst.save(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("korean_collection", type=Path)
    parser.add_argument("math_font", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.korean_collection, args.math_font, args.output)
