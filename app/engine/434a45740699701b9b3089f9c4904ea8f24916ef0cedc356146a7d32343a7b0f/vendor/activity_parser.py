import re
from datetime import datetime, timedelta


def normalize_text(text):
    return (
        text.replace("\r", "\n")
        .replace("\u3000", " ")
        .replace("～", "~")
        .replace("∼", "~")
        .replace("－", "-")
        .replace("–", "-")
        .replace("—", "-")
    )


def extract_mentor_name(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    for i, line in enumerate(lines):
        if line == "멘토명" and i + 1 < len(lines):
            return lines[i + 1]

    raise ValueError("멘토명을 찾을 수 없습니다.")


def to_yyyymmdd(date_text):
    compact = re.sub(r"\D", "", date_text)
    if len(compact) == 8:
        year = int(compact[:4])
        month = int(compact[4:6])
        day = int(compact[6:8])
        validate_date(year, month, day, date_text)
        return f"{year:04d}{month:02d}{day:02d}"

    nums = re.findall(r"\d+", date_text)

    if len(nums) >= 3:
        year = int(nums[0])
        month = int(nums[1])
        day = int(nums[2])
        validate_date(year, month, day, date_text)
        return f"{year:04d}{month:02d}{day:02d}"

    raise ValueError(f"날짜 형식을 인식할 수 없습니다: {date_text}")


def to_copyable_date_line(date_text):
    yyyymmdd = to_yyyymmdd(date_text)
    return f"{yyyymmdd[:4]}.{yyyymmdd[4:6]}.{yyyymmdd[6:8]}."


def to_hhmm(time_text):
    compact = re.sub(r"\D", "", time_text)
    if len(compact) == 4:
        hour = int(compact[:2])
        minute = int(compact[2:4])
        validate_time(hour, minute, time_text)
        return f"{hour:02d}{minute:02d}"

    nums = re.findall(r"\d+", time_text)

    if len(nums) >= 2:
        hour = int(nums[0])
        minute = int(nums[1])
        validate_time(hour, minute, time_text)
        return f"{hour:02d}{minute:02d}"

    raise ValueError(f"시간 형식을 인식할 수 없습니다: {time_text}")


def validate_date(year, month, day, original):
    try:
        datetime(year, month, day)
    except ValueError as exc:
        raise ValueError(f"존재하지 않는 날짜입니다: {original}") from exc


def validate_time(hour, minute, original):
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"존재하지 않는 시간입니다: {original}")


def calc_duration(start_hhmm, end_hhmm):
    start = datetime.strptime(start_hhmm, "%H%M")
    end = datetime.strptime(end_hhmm, "%H%M")

    if end < start:
        end += timedelta(days=1)

    diff = end - start
    total_minutes = diff.seconds // 60

    hours = total_minutes // 60
    minutes = total_minutes % 60

    return f"{hours:02d}{minutes:02d}"


def find_time_line_after_date(lines, date_index, time_pattern):
    for j in range(date_index + 1, min(date_index + 4, len(lines))):
        if time_pattern.search(lines[j]):
            return lines[j]

    for window_size in range(2, 4):
        for start in range(date_index + 1, min(date_index + 4, len(lines))):
            end = min(start + window_size, len(lines))
            combined = " ".join(lines[start:end])
            if time_pattern.search(combined):
                return combined

    return None


def extract_activities(text):
    text = normalize_text(text)

    if "활동 평가" in text:
        text = text.split("활동 평가")[0]

    lines = [line.strip() for line in text.splitlines() if line.strip()]

    activities = []

    date_pattern = re.compile(
        r"^\[?\(?【?\s*\d{4}\s*(?:[.\-/년])\s*\d{1,2}\s*(?:[.\-/월])\s*\d{1,2}\s*(?:\.+|일)?\s*(?:\([월화수목금토일]\))?\s*】?\)?\]?$"
    )

    time_pattern = re.compile(
        r"\(?\s*\d{1,2}\s*(?::|시)\s*\d{2}\s*(?:분)?\s*(?:~|-)\s*\d{1,2}\s*(?::|시)\s*\d{2}\s*(?:분)?\s*\)?"
    )

    for i, line in enumerate(lines):
        if not date_pattern.search(line):
            continue

        date_value = to_yyyymmdd(line)

        time_line = find_time_line_after_date(lines, i, time_pattern)

        if not time_line:
            copyable_date = to_copyable_date_line(line)
            raise ValueError(
                f"활동시간을 찾을 수 없습니다.\n\n"
                f"문제 날짜: {line}\n\n"
                f"아래 예시처럼 한글파일을 수정해주세요.\n\n"
                f"{copyable_date}\n"
                f"( 10 : 00 ~ 11 : 00 )\n"
                f"멘티집"
            )

        normalized_time_line = normalize_text(time_line)
        times = re.findall(r"\d{1,2}\s*(?::|시)\s*\d{2}\s*(?:분)?", normalized_time_line)

        if len(times) != 2:
            raise ValueError(
                f"시작시간/종료시간을 인식할 수 없습니다.\n\n"
                f"문제 시간: {time_line}\n\n"
                f"예시:\n"
                f"( 10 : 00 ~ 11 : 00 )"
            )

        start = to_hhmm(times[0])
        end = to_hhmm(times[1])
        duration = calc_duration(start, end)

        activities.append({
            "활동일자": date_value,
            "시작시간": start,
            "활동시간": duration,
            "활동내용": "멘토링 활동",
        })

    inline_activities = extract_inline_activities(text)
    if inline_activities:
        seen = {
            (item["활동일자"], item["시작시간"], item["활동시간"], item["활동내용"])
            for item in activities
        }
        for item in inline_activities:
            key = (item["활동일자"], item["시작시간"], item["활동시간"], item["활동내용"])
            if key not in seen:
                activities.append(item)
                seen.add(key)

    if not activities:
        raise ValueError(
            "활동일자를 찾을 수 없습니다.\n\n"
            "아래 예시처럼 한글파일을 수정해주세요.\n\n"
            "2026.05.03.\n"
            "( 10 : 00 ~ 11 : 00 )\n"
            "멘티집"
        )

    activities.sort(key=lambda x: (x["활동일자"], x["시작시간"]))
    return activities


def extract_inline_activities(text):
    activities = []
    date_pattern = re.compile(
        r"\d{4}\s*(?:[.\-/년])\s*\d{1,2}\s*(?:[.\-/월])\s*\d{1,2}\s*(?:\.+|일)?\s*(?:\([월화수목금토일]\))?"
    )
    time_range_pattern = re.compile(
        r"\(?\s*(\d{1,2}\s*(?::|시)\s*\d{2}\s*(?:분)?)\s*(?:~|-)\s*(\d{1,2}\s*(?::|시)\s*\d{2}\s*(?:분)?)\s*\)?"
    )

    for match in date_pattern.finditer(text):
        search_area = text[match.end():match.end() + 120]
        time_match = time_range_pattern.search(search_area)
        if not time_match:
            continue

        date_value = to_yyyymmdd(match.group(0))
        start = to_hhmm(time_match.group(1))
        end = to_hhmm(time_match.group(2))
        duration = calc_duration(start, end)
        activities.append({
            "활동일자": date_value,
            "시작시간": start,
            "활동시간": duration,
            "활동내용": "멘토링 활동",
        })

    unique = {}
    for activity in activities:
        key = (activity["활동일자"], activity["시작시간"], activity["활동시간"])
        unique[key] = activity
    return list(unique.values())
