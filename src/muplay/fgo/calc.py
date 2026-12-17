"""FGO ダメージ計算モデル ``FGOCalc`` の Python 移植。

移植元（読み取り専用・変更禁止）
    ``fgo-calc-src/FGO スクショ火力計算.html`` の **L296–L478**
    （``const FGOCalc = (() => { ... })();``）。この範囲が仕様の唯一の真源。
    入力状態 ``S`` の正式仕様は同ファイル **L481–L507** の ``fresh()``。
    データは ``src/muplay/fgo/data/fgo-data.json``（``{ver,svt,mc,cls,rel,attr,cur,cs,gs}``）。

数値の約束
    効果値は **per-mille**（``v/1000`` が倍率に対する加算、表示上の % は ``v/10``）。
    ``k == "flat"`` だけが素の加算ダメージ（割合ではない）。

集約係数 ``T``（``sum_effects`` の戻り値）の意味
    ``atk`` / ``def``      攻撃力・防御力アップ（倍率への加算）
    ``card[c]``            c 種カードの性能アップ。``c == 0`` は全カード共通
                           （c は 1=Arts, 2=Buster, 3=Quick, 4=Extra）
    ``catk[c]``            **コマンドカードのみ有効**（宝具には無効）の威力アップ
    ``cnp[c]``             **宝具のみ有効**のカード性能アップ
    ``np``                 宝具威力アップ
    ``boost``              宝具バフの重複上限（**最大値**であって合計ではない。
                           ``T.np * (1 + T.boost)`` に使われる）
    ``pow``                威力アップ（宝具・カード共通の最終倍率）
    ``crit`` / ``critc[c]`` クリティカル威力アップ（全カード / 種別指定）
    ``flat``               加算ダメージ（神性など）。宝具では ``flat * ダメージブロック数``
    ``oc``                 OC 段階の加算。最終 OC は ``max(1, min(5, 入力OC + T.oc))``
    ``spd``                **特攻**（対象への加算倍率 ``1 + T.spd``）
    ``spdef``              防御無視／敵防御低下（``max(0, 1 - 敵spdef - T.spdef)``）

入力条件と JS 互換の扱い
    * 不正なレベルと相性は ConfigError。追加バフの省略値は 0。範囲外の属性倍率は 0。
    * 攻撃者のスロット番号が範囲外なら IndexError。
    * ``Math.floor`` → ``math.floor``（床。負数は切り下げ。``int()`` の切り捨ては使わない）
    * ``svtAtk`` の ``Math.max(1, Math.min(c.length - 1, lv))`` を
      「引き数順・上限 ``len(cur[g]) - 1``」そのままに再現（``lv <= 0`` でも index 1 になる）
    * JS の配列外の参照は ``undefined``（負 index もラップしない）→ ``_list_get`` で ``None`` を返す
    * ``x || 0`` / ``!svt`` / ``key in S.ov`` / ``S.att.se === null || undefined`` /
      ``+S.enemy.aff``（文字列 "1.2" の数値化）等の truthy/falsy・単項 ``+`` をヘルパーで模倣
    * ``Object.assign`` のマージ順序＝キー挿入順、``new Set`` の重複除去、
      浮動小数の演算順序（``common`` の左から順の乗算、``firstB + CARDVAL[t] * (1 + 0.2 * i) * cardMod``）を踏写
    * ``killProb`` の meet-in-the-middle（各 hit が 0.900〜1.099 を 200 等分割で独立に引く前提）を
      ``bisect_left`` による lower_bound 二分探索で再現

公開関数: ``compute``, ``gv``, ``svt_atk``, ``collect``, ``sum_effects``, ``kill_prob``, ``enemy_traits``

入力辞書 ``S`` の必須キー（値の形は L494–L507 の ``fresh()`` と同一）
    ``slots``      3 要素。``{id, ver[3], used[3], lv[3]}``
    ``atkSlot``    0..2
    ``att``        ``{lv, fou, ce, npv, nplv, oc, append, cs, gs, hp, se, seN, atkOv}``
    ``mc``         ``{id, lv, used[3]}``
    ``enemy``      ``{cls, attr, aff, spdef, hp, n}``（``aff`` は ``"auto"`` か数値／数値文字列）
    ``extra``      ``{ev, atk, def, b, a, q, np, pow, crit, flat, spd}``（% 表記の手動バフ）
    ``ov``         ``{効果key: bool}`` の ON/OFF 上書き（無くても動く）
    ``chain``      ``{cards[3], crit[3], ex}``（``cards`` は ``"A"|"B"|"Q"|"NP"``）
"""

from __future__ import annotations

import math
import re
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from typing import Any

from ..config import parse_affinity
from ..errors import ConfigError

__all__ = [
    "ATTR_TR",
    "CARDVAL",
    "RNG",
    "collect",
    "compute",
    "enemy_traits",
    "gv",
    "kill_prob",
    "sum_effects",
    "svt_atk",
]

# L298–300
CARDVAL: dict[int, float] = {1: 1.0, 2: 1.5, 3: 0.8}  # Arts, Buster, Quick
ATTR_TR: list[int] = [202, 200, 201, 203, 204]  # human, sky, earth, star, beast
RNG: dict[str, float] = {"min": 0.9, "avg": 1.0, "max": 1.099}

CARDMAP: dict[str, int] = {"A": 1, "B": 2, "Q": 3}  # L449 の { A: 1, B: 2, Q: 3 }


class _Undefined:
    """JS の ``undefined`` 相当（JSON 経由では ``None`` に潰れるので通常は使わない）。"""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - デバッグ表示用
        return "undefined"


undefined_sentinel = _Undefined()


# -------------------------------------------------- JS の意味を再現するヘルパ
def _truthy(x: Any) -> bool:
    """JS の truthy 判定。``[]`` / ``{}`` は truthy（Python と逆なので型で先に除外する）。"""
    if x is None or x is False or (isinstance(x, float) and math.isnan(x)):
        return False
    if isinstance(x, (list, dict)):
        return True
    return bool(x)


def _or(x: Any, default: Any) -> Any:
    """JS の ``x || default``。"""
    return x if _truthy(x) else default


def _num(x: Any) -> float:
    """数値として使う ``x || 0``。文字列は JS と同じく数値化（parse 不能なら NaN）。"""
    if x is None or x is False:
        return 0.0
    if isinstance(x, bool):
        return 1.0 if x else 0.0
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        s = x.strip()
        if not s:
            return 0.0
        try:
            return float(s)
        except ValueError:
            return float("nan")
    return 0.0


def _index(value: Any, field: str, *, minimum: int | None = None) -> int:
    """JS の整数表記にそろえ、計算に使えない添字を拒否する。"""
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value):
        value = int(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{field} は整数で指定してください")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{field} は {minimum} 以上で指定してください")
    return int(value)


def _version_key(value: Any) -> str:
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def _gt0(x: Any) -> bool:
    """JS の ``x > 0``（``undefined > 0`` は false、数値文字列は true になり得る）。"""
    v = _num(x)
    return v > 0


def _fmax(a: float, b: float) -> float:
    """JS の ``Math.max(a, b)``（引き数順を保存）。"""
    return a if a >= b else b


def _fmin(a: float, b: float) -> float:
    """JS の ``Math.min(a, b)``。"""
    return a if a <= b else b


def _obj_get(obj: Any, key: Any) -> Any:
    """JS の ``obj[key]``。数値 key は文字列へ coerce されるので両方の形で試す。"""
    if not isinstance(obj, dict):
        return None
    if key in obj:
        return obj[key]
    if isinstance(key, bool):
        alt = str(int(key))
    elif isinstance(key, str):
        return obj.get(int(key)) if re.fullmatch(r"0|[1-9][0-9]*", key) else None
    else:
        alt = _version_key(key)
    return obj[alt] if alt in obj else None


def _list_get(lst: Any, idx: Any) -> Any:
    """JS の ``arr[i]``。範囲外・負 index・非整数は ``undefined``（負 index のラップはない）。"""
    if not isinstance(lst, list) or idx is None:
        return None
    if isinstance(idx, str) and re.fullmatch(r"0|[1-9][0-9]*", idx):
        idx = int(idx)
    if isinstance(idx, bool) or not isinstance(idx, (int, float)):
        return None
    if isinstance(idx, float) and not idx.is_integer():
        return None
    i = int(idx)
    if i < 0 or i >= len(lst):
        return None
    return lst[i]


# -------------------------------------------------- L302–306
def gv(x: Any, lv: Any = None, oc: Any = None) -> Any:
    """効果値の実効値。

    ``x`` が ``{"o": [...]}`` なら OC 段階で、配列ならスキル Lv／NP Lv で引く。
    いずれも ``min(指定, 長さ) - 1`` でクランプされ、指定が falsy なら 1 扱い。
    スカラーはそのまま、falsy は 0（JS の ``x || 0``）。
    """
    if isinstance(x, dict):
        o = x["o"]
        x = _list_get(o, _fmin(_index(_or(oc, 1), "oc"), len(o) if isinstance(o, list) else 0) - 1)
    if isinstance(x, list):
        return _list_get(x, _fmin(_index(_or(lv, 1), "lv"), len(x)) - 1)
    return _or(x, 0)


# -------------------------------------------------- L307–310
def svt_atk(D: dict[str, Any], svt: dict[str, Any], lv: Any) -> int:
    """成長曲線 ``D.cur[svt.g]`` からレベル ``lv`` の基礎攻撃力。

    index は ``max(1, min(len(cur) - 1, lv))``。``lv <= 0`` でも index 1（Lv1 相当）、
    ``lv`` が曲線長を超えると末尾にクランプされる。
    """
    c = _obj_get(D.get("cur"), svt["g"])
    if not isinstance(c, list):
        raise KeyError(f"no growth curve for g={svt['g']!r}")
    idx = _fmax(1, _fmin(len(c) - 1, _index(lv, "att.lv")))
    r = _num(_list_get(c, idx))
    return math.floor(_num(svt["ab"]) + (_num(svt["am"]) - _num(svt["ab"])) * r / 1000)


# -------------------------------------------------- L311–317
def enemy_traits(D: dict[str, Any], S: dict[str, Any]) -> set[int]:
    """敵が持つ特性 ID（クラス特性 + 属性特性）。条件付き効果 ``e.oi`` / 宝具 ``d.tl`` の判定に使う。"""
    t: set[int] = set()
    enemy = S.get("enemy", {})
    cls_key = enemy.get("cls")
    cls = _obj_get(D.get("cls"), cls_key)
    if _truthy(cls_key) and _truthy(cls):
        t.add(cls["tr"])
    attr = enemy.get("attr")
    if attr is not None and _index(attr, "enemy.attr") >= 0:
        tr_id = _list_get(ATTR_TR, int(attr))  # JS では範囲外は undefined が add される（実害なし）
        if tr_id is not None:
            t.add(tr_id)
    return t


def _cond_ok(e: dict[str, Any], tr: set[int]) -> bool:
    """L317 ``condOK``。``e.q`` 付きで ``e.oi`` が無い効果は常に非該当（``def`` は false）。"""
    if not _truthy(e.get("q")):
        return True
    oi = e.get("oi")
    if oi is None:
        return False
    return bool(oi) and any(x in tr for x in oi)


# -------------------------------------------------- L320–355
def collect(D: dict[str, Any], S: dict[str, Any], by_id: dict[str, Any] | None = None, oc: Any = None) -> list[dict[str, Any]]:
    """発動中のすべてのダメージ関連効果を「現在効くか」付きで列挙する。

    各要素のキーは JS と同一順: ``key, grp, e, val, used, applicable, enabled, on, title``。
    ``grp`` は ``s<枠>.<skill>``, ``m.<skill>``, ``p``, ``a``, ``cs``, ``gs``, ``npPre``, ``npPost``。
    ``npPre``/``npPost`` は宝具の攻撃前後の効果で、``grp`` が ``"np"`` で始まるものは
    通常攻撃の合算（``Tbase``）から除外される。
    """
    byId = _by_id(D, by_id)
    out: list[dict[str, Any]] = []
    tr = enemy_traits(D, S)
    A = _index(S.get("atkSlot", 0), "atkSlot")
    slot = _list_get(S.get("slots", []), A)
    if slot is None:
        raise IndexError("S.atkSlot out of range")
    ov = S.get("ov") or {}
    att = S.get("att", {})

    def push(
        key: str,
        grp: str,
        e: dict[str, Any],
        lv: Any,
        used: bool,
        applicable: bool,
        title: Any,
        ocv: Any = None,
    ) -> None:
        default = applicable and _cond_ok(e, tr)
        enabled = ov[key] if key in ov else default
        out.append(
            {
                "key": key,
                "grp": grp,
                "e": e,
                "val": gv(e.get("v"), _index(_or(lv, 1), "skill level", minimum=0), ocv),
                "used": used,
                "applicable": applicable,
                "enabled": enabled,
                "on": used and enabled,
                "title": title,
            }
        )

    for i, sl in enumerate(S.get("slots", [])):
        svt = _obj_get(byId, sl.get("id"))
        if not svt:
            continue
        for k, vers in enumerate(svt.get("sk", [])):
            v = _fmin(_index(_or(_list_get(sl.get("ver"), k), 0), "slots.ver"), len(vers) - 1)
            sk = _list_get(vers, v)
            if not sk:
                continue
            used = _truthy(_list_get(sl.get("used"), k))
            for j, e in enumerate(sk.get("e", [])):
                tgt = e.get("t")
                if tgt == "s":
                    app = i == A
                elif tgt == "x":
                    app = i != A
                else:
                    app = True
                push(
                    f"s{i}.{k}.{_version_key(v)}.{j}",
                    f"s{i}.{k}",
                    e,
                    _list_get(sl.get("lv"), k),
                    used,
                    app,
                    sk.get("n"),
                )

    mcS = S.get("mc", {})
    mc = next((m for m in D.get("mc", []) if m.get("i") == mcS.get("id")), None)
    if mc:
        for k, sk in enumerate(mc.get("sk", [])):
            used = _truthy(_list_get(mcS.get("used"), k))
            for j, e in enumerate(sk.get("e", [])):
                push(f"m{mc['i']}.{k}.{j}", f"m.{k}", e, mcS.get("lv"), used, e.get("t") != "s", sk.get("n"))

    svt = _obj_get(byId, slot.get("id"))
    if svt:
        for j, e in enumerate(svt.get("ps", [])):
            push(f"p{svt['i']}.{j}", "p", e, 1, True, True, "クラススキル")
        for j, e in enumerate(svt.get("ap", [])):
            push(f"a{svt['i']}.{j}", "a", e, 10, _truthy(att.get("append")), True, "アペンド")
        for j, e in enumerate(_or(D.get("cs"), [])):
            push(f"cs.{j}", "cs", e, 1, _truthy(att.get("cs")), True, "クラススコア")
        for j, e in enumerate(_or(D.get("gs"), [])):
            push(f"gs.{j}", "gs", e, 1, _truthy(att.get("gs")), True, "グランドスコア")
        np_list = svt.get("np", [])
        np = _list_get(np_list, _fmin(_index(_or(att.get("npv"), 0), "att.npv"), len(np_list) - 1))
        if np:
            npv = _or(att.get("npv"), 0)
            nplv = _index(_or(att.get("nplv"), 1), "att.nplv", minimum=0)
            for j, e in enumerate(np.get("f", [])):
                if e.get("k") == "dmg":
                    continue
                key = f"n{svt['i']}.{_version_key(npv)}.{j}"
                default = (not _truthy(e.get("post"))) and _cond_ok(e, tr)
                enabled = ov[key] if key in ov else default
                out.append(
                    {
                        "key": key,
                        "grp": "npPost" if _truthy(e.get("post")) else "npPre",
                        "e": e,
                        "val": gv(e.get("v"), nplv, oc),
                        "used": True,
                        "applicable": True,
                        "enabled": enabled,
                        "on": enabled,
                        "title": np.get("n"),
                    }
                )
    return out


def _by_id(D: dict[str, Any], by_id: dict[str, Any] | None) -> dict[str, Any]:
    """``byId`` ビルダ（JS の ``D.svt.forEach(s => byId[s.i] = s)`` 相当）。省略時の既定値。"""
    if by_id is not None:
        return by_id
    return {s["i"]: s for s in D.get("svt", [])}


# -------------------------------------------------- L357–383
def sum_effects(items: Iterable[dict[str, Any]], X: dict[str, Any] | None = None) -> dict[str, Any]:
    """``on`` 付き効果を倍率 ``T`` に合算する。``X`` は手動バフ（``S.extra``、% 表記）。

    加算順（``X`` は最後に ``atk, def, np, pow, crit, card[2], card[1], card[3], flat, spd``
    の順）は JS の文の順序と同一。浮動小数の結合順が変わると末尾ビットがズレるため変えない。
    """
    T: dict[str, Any] = {
        "atk": 0,
        "def": 0,
        "card": [0, 0, 0, 0, 0],
        "catk": [0, 0, 0, 0, 0],
        "cnp": [0, 0, 0, 0, 0],
        "np": 0,
        "pow": 0,
        "crit": 0,
        "critc": [0, 0, 0, 0, 0],
        "flat": 0,
        "boost": 0,
        "oc": 0,
        "spd": 0,
        "spdef": 0,
    }
    for it in items:
        if not it.get("on"):
            continue
        e = it["e"]
        v = _num(it["val"])
        c = e.get("c")
        cs: Sequence[Any] = c if isinstance(c, list) else ([c] if _truthy(c) else [0])
        k = e.get("k")
        if k == "atk":
            T["atk"] += v / 1000
        elif k == "def":
            T["def"] += v / 1000
        elif k == "card":
            for ci in cs:
                T["card"][ci] += v / 1000
        elif k == "catk":  # command cards only, not NP
            for ci in cs:
                T["catk"][ci] += v / 1000
        elif k == "cnp":  # NP only
            for ci in cs:
                T["cnp"][ci] += v / 1000
        elif k == "np":
            T["np"] += v / 1000
        elif k == "pow":
            T["pow"] += v / 1000
        elif k == "crit":
            for ci in cs:
                if ci:
                    T["critc"][ci] += v / 1000
                else:
                    T["crit"] += v / 1000
        elif k == "flat":
            T["flat"] += v
        elif k == "boost":
            T["boost"] = _fmax(T["boost"], v / 1000)
        elif k == "oc":
            T["oc"] += v
        elif k == "spd":
            T["spd"] += v / 1000
        elif k == "spdef":
            T["spdef"] += v / 1000
        # 不明な k は JS の switch（default 無し）と同様に無視
    if X is not None:  # JS の ``if (X)``。空 dict でも JS では truthy なので None 判定にする
        T["atk"] += _num(X.get("atk")) / 100
        T["def"] += _num(X.get("def")) / 100
        T["np"] += _num(X.get("np")) / 100
        T["pow"] += (_num(X.get("pow")) + _num(X.get("ev"))) / 100
        T["crit"] += _num(X.get("crit")) / 100
        T["card"][2] += _num(X.get("b")) / 100
        T["card"][1] += _num(X.get("a")) / 100
        T["card"][3] += _num(X.get("q")) / 100
        T["flat"] += _num(X.get("flat"))
        T["spd"] += _num(X.get("spd")) / 100
    return T


# -------------------------------------------------- L385–396
def kill_prob(hits: list[dict[str, Any]], hp: float) -> float:
    """全 hit が独立に 0.900〜1.099（200 等分割）を引くと仮定した撃破確率。

    チェインの最大 4 回を想定する。入力数に対して必要メモリは指数的に増える。
    meet-in-the-middle: 前半・後半の合計分布を作り、後半を昇順ソートして、各前半合計に対し
    ``hp - a`` 以上を満たす最初の位置を lower_bound（JS の二分探索と同一）で数える。
    """
    if not hits:
        return 0.0

    def sums(part: Sequence[dict[str, Any]]) -> list[float]:
        acc: list[float] = [0.0]
        for h in part:
            b = _num(h.get("b"))
            flat = _num(h.get("flat"))
            steps = [math.floor(b * (900 + i) / 1000 + flat) for i in range(200)]
            nxt: list[float] = []
            app = nxt.append
            for a in acc:
                for s in steps:
                    app(a + s)
            acc = nxt
        return acc

    mid = math.ceil(len(hits) / 2)
    A = sums(hits[:mid])
    B = sorted(sums(hits[mid:]))
    ok = 0
    hpf = _num(hp)
    for a in A:
        need = hpf - a
        ok += len(B) - bisect_left(B, need)
    return ok / (len(A) * len(B))


# -------------------------------------------------- L398–475
def compute(D: dict[str, Any], S: dict[str, Any], by_id: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """編成・敵状態 ``S`` から火力を計算する。

    アタッカー枠が Resolve できなければ ``None``（JS の ``if (!svt) return null``）。
    戻り値のキーと順序は JS と同一:
    ``kill, npMulti, autoAtk, svt, atk, lv, classAtk, aff, autoAff, attr, oc, items,
    Tbase, Tnp, np, npObj, rows, total, flags``
    """
    byId = _by_id(D, by_id)
    slot = _list_get(S.get("slots", []), S.get("atkSlot", 0))
    if slot is None:
        raise IndexError("S.atkSlot out of range")
    svt = _obj_get(byId, slot.get("id"))
    if not svt:
        return None
    att = S.get("att", {})
    enemy = S.get("enemy", {})
    X = S.get("extra")

    for field in ("lv", "fou", "ce", "atkOv", "hp", "seN"):
        value = att.get(field)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)):
            raise ConfigError(f"att.{field} は有限の数値で指定してください")
    if X is not None and (not isinstance(X, dict) or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in X.values())):
        raise ConfigError("extra の各項目は有限の数値で指定してください")
    first = collect(D, S, byId, 1)
    T0 = sum_effects([i for i in first if not str(i["grp"]).startswith("np")], X)
    oc = _fmax(1, _fmin(5, _index(_or(att.get("oc"), 1), "att.oc") + T0["oc"]))
    items = collect(D, S, byId, oc)
    base = [i for i in items if not str(i["grp"]).startswith("np")]
    Tbase = sum_effects(base, X)
    Tnp = sum_effects(base + [i for i in items if i["grp"] == "npPre"], X)
    Tafter = sum_effects(items, X)

    lv = _or(att.get("lv"), svt["lm"])
    autoAtk = svt_atk(D, svt, lv) + _num(_or(att.get("fou"), 0)) + _num(_or(att.get("ce"), 0))
    atkOv = att.get("atkOv")
    atk = _num(atkOv) if _gt0(atkOv) else autoAtk
    cls = _obj_get(D.get("cls"), svt["c"])
    classAtk = _num(cls["ar"]) / 1000
    relc = _obj_get(D.get("rel"), svt["c"]) or {}
    autoAff = _or(_obj_get(relc, enemy.get("cls")), 1000) / 1000
    aff = autoAff if enemy.get("aff") == "auto" else parse_affinity(enemy.get("aff"))
    ea = enemy.get("attr")
    if ea is not None and _index(ea, "enemy.attr") >= 0:
        attr = _num(_list_get(_list_get(D.get("attr"), svt["a"]), int(ea))) / 1000
    else:
        attr = 1
    spdef = _num(_or(enemy.get("spdef"), 0)) / 100

    def common(T: dict[str, Any]) -> float:
        """共通のベース値。乗算順は JS の left-to-right と一致させること。"""
        return float(
            atk
            * classAtk
            * aff
            * attr
            * 0.23
            * _fmax(0, 1 + T["atk"] + T["def"])
            * _fmax(0, 1 - spdef - T["spdef"])
            * (1 + T["spd"])
        )

    def card_mod(T: dict[str, Any], c: Any) -> float:
        """コマンドカードのカード倍率（``catk`` は宝具に無効なのでこちら側だけ）。"""
        return _fmax(0, 1 + T["card"][c] + T["card"][0] + T["catk"][c] + T["catk"][0])

    def np_card_mod(T: dict[str, Any], c: Any) -> float:
        """宝具のカード倍率（``cnp`` は宝具のみ）。"""
        return _fmax(0, 1 + T["card"][c] + T["card"][0] + T["cnp"][c] + T["cnp"][0])

    def tri(b: float, flat: float) -> dict[str, int]:
        """ランダム幅（0.900 / 1.000 / 1.099）＋加算値。``Math.floor`` は床。"""
        return {
            "min": math.floor(b * RNG["min"] + flat),
            "avg": math.floor(b * RNG["avg"] + flat),
            "max": math.floor(b * RNG["max"] + flat),
        }

    # Noble Phantasm
    np_list = svt.get("np", [])
    np = _list_get(np_list, _fmin(_index(_or(att.get("npv"), 0), "att.npv"), len(np_list) - 1))
    dmgs = [f for f in (np.get("f", []) if np else []) if f.get("k") == "dmg"]
    tr = enemy_traits(D, S)
    npInfo: dict[str, Any] | None = None
    if dmgs:
        T = Tnp
        b = 0.0
        parts: list[dict[str, Any]] = []
        for d in dmgs:
            mult = _num(gv(d.get("v"), att.get("nplv"), oc)) / 1000
            se = 1.0
            seKind: str | None = None
            seAuto = False
            has_v2 = d.get("v2") is not None
            if d.get("ty") == "HpratioLow":
                # 敵／自身 HP が低いほど伸びる宝具: tg を (1 - hp%) 倍で加算
                mult += _num(gv(d.get("tg"), att.get("nplv"), oc)) / 1000 * (
                    1 - _fmax(0, _fmin(100, _num(att.get("hp")))) / 100
                )
                seKind = "hp"
            elif d.get("co") is not None or has_v2:
                co = _num(gv(d.get("co"), att.get("nplv"), oc))
                v2 = _num(gv(d.get("v2"), att.get("nplv"), oc))
                tl = d.get("tl")
                seAuto = bool(tl) and any(x in tr for x in tl)
                se_flag = att.get("se")
                se_on = seAuto if (se_flag is None or isinstance(se_flag, _Undefined)) else se_flag
                if has_v2 and co > 0:
                    # 対象数×加算（count 型）。mx があれば上限、seN が個数
                    seKind = "count"
                    mx = d.get("mx")
                    seN = _num(_or(att.get("seN"), 0))
                    n = _fmin(_num(mx), seN) if _truthy(mx) else seN
                    n = _fmax(0, n)
                    se = (v2 + co * n) / 1000
                else:
                    # 特性一致（または手動 ON）で加算（toggle 型）
                    seKind = "toggle"
                    se = (_num(v2) if has_v2 else _num(co)) / 1000 if _truthy(se_on) else 1
            npMod = T["np"] * (1 + T["boost"])
            one = (
                common(T)
                * mult
                * _num(CARDVAL.get(np["c"]))
                * np_card_mod(T, np["c"])
                * _fmax(0.001, 1 + T["pow"] + npMod)
                * se
            )
            b += one
            parts.append(
                {
                    "mult": mult,
                    "se": se,
                    "seKind": seKind,
                    "seAuto": seAuto,
                    "max": _or(d.get("mx"), 0),
                    "npMod": npMod,
                }
            )
        npInfo = {
            "card": np["c"],
            "name": np["n"],
            "oc": oc,
            "parts": parts,
            "T": T,
        }
        npInfo.update(tri(b, _num(T["flat"]) * len(dmgs)))
        npInfo["base"] = b

    # Command card chain
    ch = S.get("chain", {})
    cards = ch.get("cards", [])
    if not isinstance(cards, list) or len(cards) != 3 or any(c not in ("A", "B", "Q", "NP") for c in cards):
        raise ConfigError("chain.cards は A / B / Q / NP から 3 枚指定してください")
    types: list[Any] = [np["c"] if (c == "NP" and np) else (2 if c == "NP" else CARDMAP.get(c)) for c in cards]
    mighty = len(set(types)) == 3
    firstB = 0.5 if ((types[0] if types else None) == 2 or mighty) else 0
    bChain = all(t == 2 for t in types)
    same = all(t == (types[0] if types else None) for t in types)
    T = Tbase
    rows: list[dict[str, Any]] = []
    for i, c in enumerate(cards):
        if c == "NP":
            if npInfo:
                rows.append(
                    {
                        "label": "宝具",
                        "card": np["c"],
                        "min": npInfo["min"],
                        "avg": npInfo["avg"],
                        "max": npInfo["max"],
                        "b": npInfo["base"],
                        "flat": _num(npInfo["T"]["flat"]) * len(dmgs),
                    }
                )
            else:
                rows.append({"label": "宝具(攻撃なし)", "card": np["c"] if np else 0, "min": 0, "avg": 0, "max": 0})
            T = Tafter
            continue
        t = types[i]
        crit = _truthy(_list_get(ch.get("crit"), i))
        b = (
            common(T)
            * (_num(firstB) + _num(CARDVAL.get(t)) * (1 + 0.2 * i) * card_mod(T, t))
            * (2 if crit else 1)
            * _fmax(0.001, 1 + T["pow"] + (_num(T["crit"]) + _num(T["critc"][t]) if crit else 0))
        )
        flat = _num(T["flat"]) + (_num(atk) * 0.2 if (bChain and t == 2) else 0)
        row = {"label": f"{i + 1}枚目", "card": t, "crit": crit, "b": b, "flat": flat}
        row.update(tri(b, flat))
        rows.append(row)
    if _truthy(ch.get("ex")):
        b = common(T) * (_num(firstB) + card_mod(T, 4)) * (3.5 if same else 2.0) * _fmax(0.001, 1 + T["pow"])
        row = {"label": "Extra", "card": 4, "b": b, "flat": _num(T["flat"])}
        row.update(tri(b, _num(T["flat"])))
        rows.append(row)

    total = {"min": 0, "avg": 0, "max": 0}
    for r in rows:
        total["min"] += r["min"]
        total["avg"] += r["avg"]
        total["max"] += r["max"]

    # Kill chance: every hit rolls 0.900..1.099 independently (200 equally likely steps).
    hp = _num(_or(enemy.get("hp"), 0))
    kill: dict[str, Any] | None = None
    if hp > 0:
        kill = {
            "np": kill_prob([{"b": npInfo["base"], "flat": _num(npInfo["T"]["flat"]) * len(dmgs)}], hp) if npInfo else None,
            "chain": kill_prob([r for r in rows if "b" in r], hp),
        }
    nT = _fmax(1, _fmin(6, _or(enemy.get("n"), 1)))
    npMulti = (
        {"n": nT, "min": npInfo["min"] * nT, "avg": npInfo["avg"] * nT, "max": npInfo["max"] * nT}
        if (npInfo and nT > 1)
        else None
    )
    return {
        "kill": kill,
        "npMulti": npMulti,
        "autoAtk": autoAtk,
        "svt": svt,
        "atk": atk,
        "lv": lv,
        "classAtk": classAtk,
        "aff": aff,
        "autoAff": autoAff,
        "attr": attr,
        "oc": oc,
        "items": items,
        "Tbase": Tbase,
        "Tnp": Tnp,
        "np": npInfo,
        "npObj": np,
        "rows": rows,
        "total": total,
        "flags": {"mighty": mighty, "bChain": bChain, "same": same, "firstB": firstB},
    }
