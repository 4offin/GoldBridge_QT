"""Configuration. Values can be overridden with environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL_VERSION = "0.1.0"

SEC_USER_AGENT = os.environ.get("RDCF_SEC_USER_AGENT", "GoldBridge GB-Quant dmytriy.shapiro@goldbridge.lu")
YAHOO_USER_AGENT = "Mozilla/5.0"  # user decision 2026-12-09: the long browser string gets HTTP 429

CACHE_DIR = Path(os.environ.get("RDCF_CACHE_DIR", ROOT / ".cache"))
OUTPUT_DIR = Path(os.environ.get("RDCF_OUTPUT_DIR", ROOT / "outputs"))
RUNS_DIR = Path(os.environ.get("RDCF_RUNS_DIR", ROOT / "runs"))

# cache time-to-live, seconds
TTL_DAILY = 24 * 3600
TTL_MONTHLY = 30 * 24 * 3600

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
DAMODARAN_INDNAME_URL = "https://pages.stern.nyu.edu/~adamodar/pc/datasets/indname.xls"
DAMODARAN_BETAS_URL = "https://pages.stern.nyu.edu/~adamodar/pc/datasets/betas.xls"
DAMODARAN_ERP_URL = "https://pages.stern.nyu.edu/~adamodar/pc/implprem/ERPbymonth.xlsx"
FRED_DGS10_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10&cosd={start}&coed={end}"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?period1={p1}&period2={p2}&interval=1d"

DEFAULT_HORIZON = 10
HIGH_GROWTH_YEARS = 3   # years at the solved growth g; then linear fade to terminal growth by DEFAULT_HORIZON
DEFAULT_AVERAGING_YEARS = 3
DEFAULT_TERMINAL_GROWTH = 0.025
FINANCIAL_SIC_RANGE = (6000, 6799)
TAX_RATE_BOUNDS = (0.0, 0.35)
TAX_RATE_FALLBACK = 0.25
TV_SHARE_FLAG = 0.75
MIN_INDUSTRY_FIRMS = 10
