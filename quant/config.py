# -*- coding: utf-8 -*-
"""全局配置：账户约束、关卡门槛、成本参数"""
import os

BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE, "data")
REPORT_DIR = os.path.join(BASE, "reports")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(REPORT_DIR, exist_ok=True)

# ---------- 账户约束 ----------
ACCOUNT = {
    "capital": 200_000,          # 起盘资金 20 万
    "max_drawdown": 0.15,        # 单策略最大回撤
    "combo_max_drawdown": 0.12,  # 组合最大回撤
    "death_line": 0.30,          # 累计回撤 30% 全部停手
    "max_leverage": 1.5,         # 总杠杆上限
    "daily_loss_stop": 0.03,     # 单日亏损 3% 停机
}

# ---------- 资金分配 ----------
ALLOCATION = [
    # 模块, 资金, 占比, 单笔上限, 备注
    ("可转债轮动", 100_000, 0.50, "1.5 万/券，8-10 只", "T+0，容量足，alpha 密度最高"),
    ("期货期限结构", 40_000, 0.20, "保证金<=2.4 万，1-2 品种", "低相关来源，轻仓"),
    ("ETF/LOF 折溢价", 30_000, 0.15, "1 万/笔", "机会型，不常开仓"),
    ("现金缓冲", 30_000, 0.15, "-", "永不打满"),
]

# ---------- 单策略过关门槛 ----------
GATE = {
    "annual_return": 0.25,     # 费后年化
    "sharpe": 1.2,
    "max_drawdown": 0.15,
    "monthly_win": 0.55,
    "capacity_multiple": 5.0,  # 容量 >= 目标资金 x5
    "cost_ratio": 0.30,        # 成本 <= 毛收益 30%
    "min_years": 2.0,          # 样本外至少 2 年
}

COMBO_GATE = {
    "sharpe": 1.5,
    "max_drawdown": 0.12,
    "max_correlation": 0.30,
}

# ---------- 成本模型参数 ----------
COST = {
    "commission_rate": 0.00025,   # 佣金 万2.5
    "min_commission": 5.0,        # 单笔最低 5 元
    "transfer_fee": 0.00001,      # 过户费 万0.1
    "stamp_duty": 0.0005,         # 印花税 万5（仅卖出）
    "slippage_bps": 3,            # 滑点 3bp
    "impact_k": 0.10,             # 冲击成本系数 k
}

# ---------- 客户端数据路径（可用环境变量覆盖） ----------
CLIENT = {
    "day_dir": os.environ.get("QMT_DAY_DIR", r"D:\htzqzyb3\history\shase\day"),
    "min_dir": os.environ.get("QMT_MIN_DIR", r"D:\htzqzyb3\history\shase\min"),
    "min5_dir": os.environ.get("QMT_MIN5_DIR", r"D:\htzqzyb3\history\shase\min5"),
}
