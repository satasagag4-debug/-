#!/usr/bin/env python3
import json
import os
import random
import sys
from datetime import datetime, timezone, timedelta

BOX_STATE_PATH = "presets/random_box_state.json"
QUEUE_PATH = "presets/queue.json"

def load_box_state():
    if os.path.exists(BOX_STATE_PATH):
        try:
            with open(BOX_STATE_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"used_boxes": [], "last_box": None}

def save_box_state(state):
    with open(BOX_STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

JST = timezone(timedelta(hours=9))
NOW = datetime.now(JST)

def parse_dt(s):
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return dt.astimezone(JST)
    except Exception:
        return None

def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--mark-box":
        box_idx = int(sys.argv[2])
        state = load_box_state()
        used = state.get("used_boxes", [])
        if box_idx not in used:
            used.append(box_idx)
        state["used_boxes"] = used
        state["last_box"] = box_idx
        save_box_state(state)
        print(f"[箱記録] 箱#{box_idx} (ID {box_idx*10+1}〜{box_idx*10+10}) を使用済みに追加 (計{len(used)}箱)")
        return

    with open("presets/queue.json", encoding="utf-8") as f:
        q = json.load(f)
    settings = q.get("settings", {})
    posts = q.get("posts", [])

    print(f"=== X定期枠 事前チェック ({NOW.strftime('%Y-%m-%d %H:%M:%S %Z')}) ===")

    # 1. 連投ガード (通常時60分)
    last_post_dt = parse_dt(settings.get("last_post_at"))
    if last_post_dt:
        diff_min = (NOW - last_post_dt).total_seconds() / 60.0
        guard_ok = diff_min >= 60.0
        print(f"[連投ガード] {'OK' if guard_ok else 'BLOCKED'} (前回: {last_post_dt.strftime('%m-%d %H:%M:%S')} / {diff_min:.1f}分前)")
    else:
        print("[連投ガード] OK (last_post_at なし)")

    # 2. 最優先指定
    np_id = settings.get("next_post_preset_id")
    if np_id is not None:
        print(f"[最優先指定] ID {np_id} (settings.next_post_preset_id)")
    else:
        print("[最優先指定] なし")

    # 3. 毎日18時前後の固定ポスト更新
    last_pin_dt = parse_dt(settings.get("last_pinned_at"))
    in_18_window = (17, 30) <= (NOW.hour, NOW.minute) <= (18, 45)
    pinned_today = last_pin_dt is not None and last_pin_dt.date() == NOW.date()
    if in_18_window and not pinned_today:
        print(f"[18時固定更新] 要実施 (過去24h以内の最勢いポストへ更新 / 前回固定: {last_pin_dt.strftime('%m-%d %H:%M') if last_pin_dt else 'なし'})")
    else:
        print(f"[18時固定更新] 不要 (現在窓外または本日更新済み / 前回: {last_pin_dt.strftime('%m-%d %H:%M') if last_pin_dt else 'なし'})")

    # 4. 勝ち馬 (24h以内対象 / 12h以内推奨 / 2回連続未達または36h超えで自動卒業)
    winners_active = []
    auto_graduated = []
    queue_modified = False
    for p in posts:
        if p.get("status") in ("held_sensitive", "pending_hold", "held_duplicate"):
            continue
        if p.get("high_performing") or p.get("must_repost_within_24h"):
            lp = parse_dt(p.get("last_posted_at"))
            hrs = (NOW - lp).total_seconds() / 3600.0 if lp else 999.0
            unmet = p.get("consecutive_under_10k", 0)
            if unmet >= 2 or hrs > 36.0:
                reason = f"2回連続未達({unmet}回)" if unmet >= 2 else f"36h超え({hrs:.0f}h前)"
                p["high_performing"] = False
                p["must_repost_within_24h"] = False
                p["graduated_at"] = NOW.isoformat(timespec="seconds")
                p["consecutive_under_10k"] = 0
                queue_modified = True
                auto_graduated.append(f"ID {p['id']}({reason})")
            else:
                winners_active.append((p["id"], p.get("title") or "", hrs, unmet))
    if queue_modified:
        with open(QUEUE_PATH, "w", encoding="utf-8") as f:
            json.dump(q, f, ensure_ascii=False, indent=2)
    print("[勝ち馬(直近)]")
    if winners_active:
        for pid, title, hrs, unmet in sorted(winners_active, key=lambda x: -x[2]):
            cd_ok = "12h空けOK" if hrs >= 12.0 else f"12h未満({hrs:.1f}h)"
            rem24 = 24.0 - hrs
            print(f"  - ID {pid} ({title[:18]}): 前回から {hrs:.1f}h [{cd_ok}] / 24h期限残り {rem24:.1f}h / 連続未達 {unmet}/2")
    else:
        print("  - 該当なし")
    if auto_graduated:
        print(f"[勝ち馬(自動卒業実行)] {', '.join(auto_graduated)}")

    # 5. 40時間経過後削除 (2026-11-16以降の投稿のみ対象・過去遡及なし)
    cutoff_start = datetime(2026, 11, 16, 0, 0, 0, tzinfo=JST)
    del_targets = []
    ENTAME_LIST_IDS = {"2122594457271070969", "2123224686641463561", "entame"}
    for p in posts:
        is_target_type = (
            p.get("source_list") in ENTAME_LIST_IDS
            or p.get("is_celebrity") is True
            or p.get("category") == "celebrity_trend"
            or p.get("delete_after_40h") is True
            or p.get("delete_after_hours") == 40
            or bool(p.get("delete_at_40h"))
        )
        if not is_target_type:
            continue
        # すでに削除済みマークがある場合はスキップ
        if any(k.startswith("post_deleted") or k.startswith("deleted_40h") for k in p.keys()):
            continue
        lp = parse_dt(p.get("last_posted_at"))
        if lp and lp >= cutoff_start:
            hrs = (NOW - lp).total_seconds() / 3600.0
            if hrs >= 40.0:
                del_targets.append((p["id"], p.get("title", ""), hrs, p.get("post_url", "")))
    print("[40h後削除対象]")
    if del_targets:
        for pid, title, hrs, url in del_targets:
            print(f"  - ID {pid} ({title[:18]}): {hrs:.1f}h経過 -> {url}")
    else:
        print("  - なし")

    # 6. エンタメリスト (21日クールダウン / 30日整理)
    entame_cd = []
    entame_drop = []
    for p in posts:
        if p.get("source_list") not in {"2122594457271070969", "2123224686641463561", "entame"}:
            continue
        lp = parse_dt(p.get("last_posted_at"))
        added = parse_dt(p.get("added_at"))
        if lp and not p.get("high_performing"):
            days = (NOW - lp).total_seconds() / 86400.0
            if days < 21.0:
                entame_cd.append(f"ID {p['id']}(残{21-days:.0f}日)")
        if added and not p.get("high_performing") and (NOW - added).total_seconds() / 86400.0 >= 30.0:
            entame_drop.append(f"ID {p['id']}")
    print(f"[エンタメリスト21日CD中] {', '.join(entame_cd) if entame_cd else 'なし'}")
    print(f"[エンタメリスト30日整理候補] {', '.join(entame_drop) if entame_drop else 'なし'}")

    # 7. 未投稿ストック数
    queued = [p["id"] for p in posts if p.get("status") == "queued"]
    print(f"[未投稿ストック] {len(queued)}件 (先頭例: {queued[:10]})")

    # 8. 本日の電車枠チェック
    train_today = []
    for p in posts:
        if p.get("is_train") is True:
            lp = parse_dt(p.get("last_posted_at"))
            if lp and lp.date() == NOW.date():
                train_today.append(p["id"])
    print(f"[本日の電車枠] {'実施済み ' + str(train_today) if train_today else '本日未投稿（電車系 is_train: true 優先対象）'}")

    # 9. 通常枠の機械的ランダム抽選（新規・古いストック区別なく均等抽選 / 直近48h以内の投稿は除外）
    recent_48h_ids = set()
    recent_24h_ids = set()
    for p in posts:
        lp = parse_dt(p.get("last_posted_at"))
        if lp:
            hrs = (NOW - lp).total_seconds() / 3600.0
            if hrs < 48.0:
                recent_48h_ids.add(p["id"])
            if hrs < 24.0:
                recent_24h_ids.add(p["id"])
    recent_5 = sorted(
        [(parse_dt(p.get("last_posted_at")), p["id"]) for p in posts if parse_dt(p.get("last_posted_at"))],
        key=lambda x: x[0],
        reverse=True,
    )[:5]
    recent_5_ids = {pid for _, pid in recent_5}
    entame_cd_ids = {int(s.split()[1].split("(")[0]) for s in entame_cd}

    def build_pool(exclude_ids):
        res = []
        for p in posts:
            st = p.get("status")
            if st not in ("queued", "posted"):
                continue
            pid = p["id"]
            if pid in exclude_ids or pid in entame_cd_ids or pid in (242, 260):
                continue
            if p.get("high_performing") or p.get("must_repost_within_24h"):
                continue
            res.append(p)
        return res

    pool = build_pool(recent_48h_ids)
    exclude_label = "直近48h以内除外"
    if not pool:
        pool = build_pool(recent_24h_ids)
        exclude_label = "直近24h以内除外(フォールバック)"
    if not pool:
        pool = build_pool(recent_5_ids)
        exclude_label = "直近5枠除外(フォールバック)"

    if pool:
        def cat_group(cat):
            c = (cat or "other").strip()
            if c in ("quiz", "quiz_puzzle", "question", "question_visual"):
                return "問題系(quiz)"
            return c

        # 当たり系統の抽出（現在勝ち馬、または直近14日以内に1万インプ/100いいね超を出した実績系統）
        hit_groups = set()
        cutoff_14d = NOW - timedelta(days=14)
        for p in posts:
            if p.get("high_performing"):
                hit_groups.add(cat_group(p.get("category")))
                continue
            if (p.get("post_count") or 0) >= 1:
                lp = parse_dt(p.get("last_posted_at") or p.get("posted_at"))
                if lp and lp >= cutoff_14d:
                    m24 = p.get("metrics_24h") or {}
                    if (m24.get("views") or 0) >= 10000 or (m24.get("likes") or 0) >= 100 or (p.get("best_views") or 0) >= 10000:
                        hit_groups.add(cat_group(p.get("category")))

        boxes = {}
        for p in pool:
            b = (p["id"] - 1) // 10
            boxes.setdefault(b, []).append(p)
        all_valid_boxes = sorted(boxes.keys())
        state = load_box_state()
        last_b = state.get("last_box")
        reset_msg = ""
        if last_b is None:
            chosen_box = all_valid_boxes[0]
        else:
            next_boxes = [b for b in all_valid_boxes if b > last_b]
            if next_boxes:
                chosen_box = next_boxes[0]
            else:
                chosen_box = all_valid_boxes[0]
                state["used_boxes"] = []
                save_box_state(state)
                reset_msg = "（全箱1周完了→先頭へ戻る）"

        box_pool = boxes[chosen_box]
        # 箱の中はランダム抽選（当たり系統がある場合は重み3倍で寄せる）
        remaining = list(box_pool)
        picks = []
        while remaining and len(picks) < 3:
            weights = [3 if cat_group(p.get("category")) in hit_groups else 1 for p in remaining]
            chosen = random.choices(remaining, weights=weights, k=1)[0]
            picks.append(chosen)
            remaining.remove(chosen)

        hit_label = ", ".join(sorted(hit_groups)) if hit_groups else "なし"
        print(f"[通常枠ランダム抽選] 10件箱分け・箱は順繰り{reset_msg} (前回箱#{last_b} → 今回箱#{chosen_box}, ID {chosen_box*10+1}〜{chosen_box*10+10}, 箱内{len(box_pool)}件) / 当たり系統寄せ(3倍): [{hit_label}] [{exclude_label}]:")
        for idx, p in enumerate(picks, 1):
            label = p.get("title") or p.get("text", "").replace("\n", " ")[:22]
            mark_hit = " ★当たり系統" if cat_group(p.get("category")) in hit_groups else ""
            print(f"  {idx}. ID {p['id']} [{p.get('status')}] ({p.get('category')}{mark_hit}) {label}  [mark: --mark-box {chosen_box}]")
    else:
        print("[通常枠ランダム抽選] 対象なし")

if __name__ == "__main__":
    main()
