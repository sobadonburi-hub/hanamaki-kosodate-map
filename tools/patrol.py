#!/usr/bin/env python3
"""ウェブ巡回ロボット（AI・トークン不使用）
花巻市の子育て・教育ページを巡回し、前回なかった新しいリンクを見つけて報告する。
初回は基準を保存するだけ。次回から「新着」を monitor/patrol_report.md に出す。
"""
import json, re, sys
from pathlib import Path
from urllib.parse import urljoin
import requests

ROOT = Path(__file__).resolve().parent.parent
SNAP = ROOT / "monitor" / "patrol_snapshot.json"
REPORT = ROOT / "monitor" / "patrol_report.md"
B = "https://www.city.hanamaki.iwate.jp/kosodate_kyoiku/"
WATCH = {
    "子育て応援サイト（トップ）": B + "kosodate/index.html",
    "子どもと出かける": B + "kosodate/odekake/index.html",
    "子どもを預ける": B + "kosodate/azukeru/index.html",
    "悩んだらまず相談": B + "kosodate/sodan/index.html",
    "家庭への支援・助成": B + "kosodate/kosodateshien/index.html",
    "保育園・幼稚園": B + "kosodate/hoikuen_yochien/index.html",
    "教育委員会": B + "kyoiku/index.html",
    "小学校・中学校": B + "kyoiku/sho_chugakko/index.html",
    "お知らせ（健康・医療・福祉）": "https://www.city.hanamaki.iwate.jp/kenko_iryo_fukushi/oshirase/index.html",
}
# 制度（補助金など）: ページ本文が変わったら知らせる
WATCH_DOCS = {
    "こども食堂・フードパントリー・学習支援の運営支援（補助金）": "https://www.city.hanamaki.iwate.jp/kenko_iryo_fukushi/oshirase/1025654.html",
}
UA = "Mozilla/5.0 (compatible; HanamakiMapPatrol/1.0)"
HOT = ["補助", "助成", "支援事業", "給付", "制度", "こども食堂", "居場所", "フリースクール", "不登校", "学習支援", "児童館", "支援センター", "学童", "放課後", "あそび", "遊び場", "公園", "ひろば", "保育", "こども園", "認定", "開所", "新設", "開設", "閉所", "休止", "廃止", "統合", "移転"]


def links(url):
    r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
    r.raise_for_status()
    r.encoding = r.apparent_encoding
    out = {}
    for m in re.finditer(r'<a[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', r.text, re.S):
        t = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        h = urljoin(url, m.group(1).replace("&amp;", "&"))
        if t and h.startswith("https://www.city.hanamaki.iwate.jp/") and h.endswith(".html"):
            out[h] = t[:60]
    return out


def doc_hash(url):
    import hashlib
    r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
    r.raise_for_status()
    r.encoding = r.apparent_encoding
    m = re.search(r"<main.*?</main>|<div id=\"honbun\".*?</div>", r.text, re.S)
    body = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", m.group(0) if m else r.text, flags=re.S)
    body = re.sub(r"\s+", " ", body)
    body = re.sub(r"\d+", "0", body)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def main():
    prev = json.loads(SNAP.read_text(encoding="utf-8")) if SNAP.exists() else None
    cur, new, errs = {}, [], []
    for name, u in WATCH.items():
        try:
            cur[name] = links(u)
        except Exception as e:
            errs.append(f"{name}：取得できませんでした（{type(e).__name__}）")
            cur[name] = (prev or {}).get(name, {})
            continue
        if prev is not None:
            for h, t in cur[name].items():  # noqa
                if h not in prev.get(name, {}):
                    new.append((name, t, h))
    docs = {}
    changed_docs = []
    for name, u in WATCH_DOCS.items():
        try:
            docs[name] = doc_hash(u)
            if prev is not None and prev.get("__docs__", {}).get(name) not in (None, docs[name]):
                changed_docs.append((name, u))
        except Exception as e:
            errs.append(f"{name}：取得できませんでした（{type(e).__name__}）")
            docs[name] = (prev or {}).get("__docs__", {}).get(name)
    cur["__docs__"] = docs
    seen, uniq = set(), []
    for n, t, h in new:
        if h not in seen:
            seen.add(h); uniq.append((n, t, h))
    lines = ["# ウェブ巡回レポート（花巻市 子育て・教育ページ）", ""]
    if prev is None:
        lines.append("初回の巡回です。現在のページ構成を基準として保存しました。次回から新着を報告します。")
    elif uniq or changed_docs:
        if changed_docs:
            lines += ["## 制度ページの内容が変わりました（補助金など）", *[f"- {n}：{u}" for n, u in changed_docs], ""]
        hot = [x for x in uniq if any(k in x[1] for k in HOT)]
        lines += [f"新しく現れたページ: {len(uniq)}件（うちマップに関係しそう: {len(hot)}件）", ""]
        if hot:
            lines += ["## マップに関係しそう", *[f"- {t}（{n}）{h}" for n, t, h in hot], ""]
        rest = [x for x in uniq if x not in hot]
        if rest:
            lines += ["## その他の新着", *[f"- {t}（{n}）{h}" for n, t, h in rest], ""]
        lines.append("※新しい施設・団体の追加や、休止・閉所の反映はClaudeに依頼してください。")
    else:
        lines.append("新しいページはありませんでした。")
    if errs:
        lines += ["", *errs]
    SNAP.write_text(json.dumps(cur, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    Path(ROOT / "monitor" / "patrol_has_findings").write_text("1" if (prev is not None and (uniq or changed_docs)) else "0")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
