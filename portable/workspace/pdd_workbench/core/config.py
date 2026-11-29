"""全局配置：路径、阈值、限速、账号。

所有可调参数集中在 `config.json`（首次运行自动生成）。
危险开关（自动同意退款）默认关闭，必须显式打开。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "output"
LOGS = ROOT / "logs"
PROFILES = ROOT / "profiles"
SHOTS = ROOT / "shots"

for _d in (DATA, OUT, LOGS, PROFILES, SHOTS):
    _d.mkdir(parents=True, exist_ok=True)

CONFIG_FILE = ROOT / "config.json"

DEFAULTS: dict = {
    "shop": {
        "name": "神思喵袜铺",
        "pdd_mall_id": "",
        "yitao_shop_code": "126127434",
        "yitao_app_key": "9018264",
    },
    "http": {
        # 1688 风控很敏感：默认慢速、串行、单会话限量
        "min_interval_sec": 3.0,
        "max_pages_per_session": 40,
        "timeout_sec": 25,
        "retries": 2,
        "cookie_file": "data/cookies/1688.json",
    },
    "pdd_client": {
        "window_title": "拼多多工作台",
        # 官方 ERP 布局基准（1271x1372），坐标按实际窗口等比缩放
        "ref_width": 1271,
        "ref_height": 1372,
        "detail_load_timeout_sec": 20,
    },
    "reconcile": {
        # 1688 退款与拼多多售后单匹配的金额容差（元）
        "amount_tolerance": 0.02,
        # 售后单落在这个状态集合里视为「待处理」
        "pending_statuses": ["等待买家退货", "买家已退货，待商家处理"],
        "pending_types": ["退款", "退货退款"],
    },
    "select": {
        "min_margin_rate": 30.0,      # 毛利率低于此值判定「不做」
        "target_margin_rate": 30.0,
        "pdd_commission_rate": 0.006,
        "weights": {
            "sales": 0.30,
            "repeat": 0.20,
            "quality": 0.20,
            "margin": 0.25,
            "freight": 0.05,
        },
    },
    "browser": {
        # 启动 Edge 时自动加载的扩展目录（相对 pdd_workbench/），默认带 1688 官方采购助手
        "extensions": ["vendor/ext/1688caigou"],
    },
    "caigou": {
        # 采购助手（Edge 插件）选品默认参数
        "port": 9600,
        "platform": "taobao",       # 插件里 douyin/pinduoduo 仍是 disabled
        "categories": ["女士内衣/男士内衣/家居服", "成人用品/情趣用品"],
        "billboards": ["hotSale", "trend"],
        "period": "week",
        "pages": 2,
        "shops": 8,
    },
    "distribute": {
        "title_max_len": 60,
        "price_factor": 1.35,          # 拼多多售价 = 成本 × 系数
        "min_profit_yuan": 2.0,
        "default_stock": 200,
    },
    "auto_refund": {
        "enabled": False,
        "max_amount": 10.0,
        "daily_cap_yuan": 100.0,
        "daily_cap_count": 20,
        "allowed_types": ["退款", "未发货退款"],
        "forbidden_statuses": ["买家已退货，待商家处理", "退货退款"],
    },
    "submit": {
        # 1688「补充描述和凭证」的默认文案。可用占位符：
        #   {kind} 售后类型 {refund} PDD退款金额 {courier} 快递公司
        #   {tracking} 退回单号 {aftersale_no} {sku}
        "desc_template": (
            "买家在拼多多申请{kind}，平台已退款¥{refund}。"
            "本单为1688代发，现申请退货退款，退回物流：{courier}{tracking}。"
        ),
        "desc_enabled": True,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    if CONFIG_FILE.exists():
        try:
            user = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            user = {}
        return _deep_merge(DEFAULTS, user)
    save(DEFAULTS)
    return dict(DEFAULTS)


def save(cfg: dict) -> None:
    tmp = CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)


CACHE: dict = {}


def get(*path: str, default=None):
    """cfg.get('select', 'min_margin_rate')"""
    if not CACHE:
        CACHE["cfg"] = load()
    cur = CACHE["cfg"]
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return default
        cur = cur[p]
    return cur


def path_of(rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip() in ("1", "true", "yes", "on")
