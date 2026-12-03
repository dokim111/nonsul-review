"""Read and display inclusive original-page ranges in the review and allocation windows."""

import re
from itertools import groupby


def format_ranges(numbers):
    result = []
    for _, group in groupby(enumerate(sorted(numbers)), key=lambda item: item[1] - item[0]):
        run = [n for _i, n in group]
        result.append(str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}")
    return ", ".join(result)


def parse_ranges(text, available):
    selected = set()
    for part in text.replace("，", ",").split(","):
        match = re.fullmatch(r"\s*(\d{1,5})(?:\s*[-–~]\s*(\d{1,5}))?\s*", part)
        if not match:
            raise ValueError("‘7’ 또는 ‘1-3, 5’처럼 원본 쪽 번호를 입력하세요.")
        start, end = int(match[1]), int(match[2] or match[1])
        if start > end or start not in available or end not in available:
            raise ValueError("쪽 번호가 원본 범위를 벗어났거나 순서가 바뀌었습니다.")
        for number in range(start, end + 1):
            if number not in available:
                raise ValueError(f"원본에 {number}쪽이 없습니다.")
            if number in selected:
                raise ValueError(f"{number}쪽이 중복되었습니다.")
            selected.add(number)
    return sorted(selected)
