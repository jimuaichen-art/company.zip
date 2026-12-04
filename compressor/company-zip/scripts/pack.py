#!/usr/bin/env python3
"""检查一个 company.zip 文件夹的格式，通过后打成压缩包。只用 Python 自带的库。

用法：
  python3 pack.py <包的文件夹> [--out 输出目录] [--name 压缩包的中文名] [--public] [--check-only]

  --public      按公开版检查（知名公司的包）。不加就按自用版检查（自己公司的包）。
  --check-only  只检查，不打包。
  --workbuddy   另打一个给 WorkBuddy 上传的包：把 SKILL.md 里 metadata 下的字段
                （display_name、description_zh、category、version、author 等）提到开头顶层。
                Claude 的格式只认 name、description、metadata 等几个顶层字段，
                所以源文件把 WorkBuddy 的字段放在 metadata 里，打包时再转换。
"""
import argparse
import os
import re
import sys
import zipfile

SKIP_DIRS = {"evals", "__pycache__", ".git"}
SKIP_FILES = {".DS_Store"}
MARKS_PUBLIC = ["〔官方〕", "〔媒体〕", "〔未证实〕", "〔推断〕"]
MARKS_PRIVATE = ["〔成文〕", "〔口述〕", "〔惯例〕", "〔推断〕", "〔未定〕"]


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def frontmatter(text):
    """返回 (字段字典, 正文)。只认最简单的 key: value 写法。"""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    fields = {}
    for line in text[3:end].strip().splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip().strip('"').strip("'")
    return fields, text[end + 4:]


def check(folder, public):
    errors, warns, notes = [], [], []
    skill = os.path.join(folder, "SKILL.md")
    if not os.path.isfile(skill):
        return ["没有 SKILL.md"], warns, notes
    text = read(skill)
    fm, body = frontmatter(text)

    allowed = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
    extra = sorted(set(fm) - allowed)
    if extra:
        errors.append("SKILL.md 开头有 Claude 不认的顶层字段：%s。WorkBuddy 的字段请放到 metadata 下面，"
                      "打包时加 --workbuddy 会自动转换" % "、".join(extra))
    name = fm.get("name", "")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
        errors.append("SKILL.md 开头的 name 要用英文小写、数字和连字符，现在是：%r" % name)
    elif name != os.path.basename(os.path.abspath(folder)):
        warns.append("name（%s）和文件夹名（%s）不一样，解压后可能认不出来" % (name, os.path.basename(os.path.abspath(folder))))
    desc = fm.get("description", "")
    if not desc:
        errors.append("SKILL.md 开头没有 description")
    elif len(desc) > 1024:
        errors.append("description 有 %d 个字，上限 1024" % len(desc))

    n_lines = text.count("\n") + 1
    if n_lines > 500:
        errors.append("SKILL.md 有 %d 行，上限 500 行，把细节挪到 references/ 里" % n_lines)

    need = ["回答步骤", "回答的样子", "文件导航", "边界"]
    need += ["常被说错的事", "原则", "前提"] if public else ["常被做错的事", "原则", "谁能定什么"]
    for kw in need:
        if not re.search(r"^#+ .*%s" % re.escape(kw), body, re.M):
            errors.append("SKILL.md 缺少带「%s」的小节" % kw)

    if public:
        if not re.search(r"不是.{0,12}官方|非官方", body):
            errors.append("公开版要在开头写明不是官方出品")
        if not re.search(r"截至\s*\d{4}", body):
            errors.append("公开版要写明资料截止日（「截至 2026-12-04」这样的写法）")
    left = re.findall(r"〔\s*〕|〔公司名〕|〔日期〕|〔例如", text)
    if left:
        errors.append("SKILL.md 里还有 %d 处模板占位符没填" % len(left))

    ref_dir = os.path.join(folder, "references")
    refs = sorted(f for f in os.listdir(ref_dir) if f.endswith(".md")) if os.path.isdir(ref_dir) else []
    if len(refs) < 3:
        errors.append("references/ 里至少要有 3 个资料文件，现在有 %d 个" % len(refs))
    if not public and "还没定的事.md" not in refs:
        errors.append("自用版要有 references/还没定的事.md")
    if public and "学不了的地方.md" not in refs:
        warns.append("公开版建议有 references/学不了的地方.md")

    marks = MARKS_PUBLIC if public else MARKS_PRIVATE
    for f in refs:
        t = read(os.path.join(ref_dir, f))
        for must in ("没查到的", "我不确定的"):
            if must not in t and f != "还没定的事.md":
                errors.append("references/%s 结尾缺「%s」一节" % (f, must))
        if "`references/%s`" % f not in text and f not in text:
            warns.append("SKILL.md 的文件导航里没提到 references/%s" % f)
        facts = [l for l in t.splitlines() if re.match(r"\s*(- |\d+\. |\|)", l) and re.search(r"\d", l)]
        sourced = [l for l in facts if "http" in l or any(m in l for m in marks) or "〔" in l]
        if facts:
            notes.append("references/%s：带数字的条目 %d 条，其中 %d 条同一行带出处或链接（%d%%，出处写在别的行的算不到）" % (
                f, len(facts), len(sourced), round(100 * len(sourced) / len(facts))))
        if not public:
            for i, l in enumerate(t.splitlines(), 1):
                if re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)", l):
                    errors.append("references/%s 第 %d 行像是手机号，自用版不放个人信息" % (f, i))
                if re.search(r"(?<!\d)\d{17}[\dXx](?!\d)", l):
                    errors.append("references/%s 第 %d 行像是身份证号" % (f, i))
                if re.search(r"(?<!\d)\d{16,19}(?!\d)", l) and not re.search(r"(?<!\d)\d{17}[\dXx](?!\d)", l):
                    errors.append("references/%s 第 %d 行像是银行卡号" % (f, i))
                if re.search(r"密码\s*[:：是为]\s*\S+", l):
                    errors.append("references/%s 第 %d 行像是写了密码" % (f, i))

    if public and not os.path.isdir(os.path.join(folder, "evals")):
        warns.append("没有 evals/ 文件夹：公开版上架前要有盲测的考题")
    return errors, warns, notes


WORKBUDDY_ORDER = ["name", "display_name", "display_name_en", "description", "description_zh",
                   "description_en", "category", "version", "author"]


def workbuddy_skill_md(text):
    """把 metadata 下的字段提到顶层，按 WorkBuddy 习惯的顺序排。"""
    end = text.find("\n---", 3)
    head, body = text[3:end].strip("\n"), text[end + 4:]
    top, meta, in_meta = {}, {}, False
    for line in head.splitlines():
        if line.startswith("metadata:"):
            in_meta = True
            continue
        if in_meta and line.startswith("  ") and ":" in line:
            k, v = line.strip().split(":", 1)
            meta[k.strip()] = v.strip()
            continue
        in_meta = False
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            top[k.strip()] = v.strip()
    merged = dict(top)
    merged.update(meta)
    keys = [k for k in WORKBUDDY_ORDER if k in merged] + [k for k in merged if k not in WORKBUDDY_ORDER]
    lines = ["%s: %s" % (k, merged[k]) for k in keys]
    for k in keys:
        if "“" in merged[k] or "”" in merged[k]:
            print("  提醒：%s 里有全角引号，WorkBuddy 可能解析失败" % k)
        if merged[k] in ("", "待定"):
            print("  提醒：%s 还没填（现在是「%s」），上传前要填上" % (k, merged[k]))
    return "---\n" + "\n".join(lines) + "\n---" + body


def pack(folder, out_dir, zip_name, workbuddy=False):
    folder = os.path.abspath(folder)
    parent, base = os.path.dirname(folder), os.path.basename(folder)
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, (zip_name or base) + ".zip")
    if os.path.exists(out):
        os.remove(out)
    files = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for dp, dns, fns in os.walk(folder):
            rel = os.path.relpath(dp, folder)
            dns[:] = sorted(d for d in dns if not (d in SKIP_DIRS and (rel == "." or d != "evals")))
            for f in sorted(fns):
                if f in SKIP_FILES or f.endswith(".pyc"):
                    continue
                p = os.path.join(dp, f)
                arc = os.path.relpath(p, parent)
                if workbuddy and arc == os.path.join(base, "SKILL.md"):
                    z.writestr(arc, workbuddy_skill_md(read(p)))
                else:
                    z.write(p, arc)
                files.append(arc)
    return out, files


def main():
    ap = argparse.ArgumentParser(description="检查并打包一个 company.zip 文件夹")
    ap.add_argument("folder")
    ap.add_argument("--out", default=".")
    ap.add_argument("--name", default=None, help="压缩包的名字，描述式，例如 胖东来公开做法-非官方整理")
    ap.add_argument("--public", action="store_true")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--workbuddy", action="store_true")
    a = ap.parse_args()

    if not os.path.isdir(a.folder):
        sys.exit("找不到文件夹：%s" % a.folder)
    errors, warns, notes = check(a.folder, a.public)
    print("检查：%s（%s）" % (a.folder, "公开版" if a.public else "自用版"))
    for n in notes:
        print("  · " + n)
    for w in warns:
        print("  提醒：" + w)
    for e in errors:
        print("  没过：" + e)
    if errors:
        sys.exit("有 %d 项没过，改好再打包。" % len(errors))
    print("  格式检查通过。")
    if a.check_only:
        return
    out, files = pack(a.folder, a.out, a.name)
    print("已打包：%s（%.0f KB，%d 个文件）" % (out, os.path.getsize(out) / 1024, len(files)))
    if a.workbuddy:
        wb_name = (a.name or os.path.basename(os.path.abspath(a.folder))) + "-WorkBuddy版"
        out2, _ = pack(a.folder, a.out, wb_name, workbuddy=True)
        print("已打包 WorkBuddy 版：%s" % out2)
    if not a.public:
        print("这是自用版，里面有经营数据，不要发到公司外面。")


if __name__ == "__main__":
    main()
