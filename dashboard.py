#!/usr/bin/env python3
"""
dashboard.py — CLI API Data Dashboard (cryptocurrency prices via CoinGecko)

Fetches live data from a public API, displays it in a clean table,
keeps a history file so trends can be charted, and can auto-refresh
on a schedule (like a lightweight cron job) — all from the terminal.

Usage
-----
    # One-off fetch and display
    python dashboard.py --coins bitcoin,ethereum,dogecoin --once

    # Auto-refresh every 60 seconds, forever (Ctrl+C to stop)
    python dashboard.py --coins bitcoin,ethereum --interval 60

    # Auto-refresh every 30s but stop after 5 refreshes (handy for demos/testing)
    python dashboard.py --coins bitcoin,ethereum --interval 30 --max-runs 5

    # Also save a matplotlib PNG chart of price history after each refresh
    python dashboard.py --coins bitcoin,ethereum --interval 60 --chart

API used: CoinGecko /simple/price (free, no API key required)
    https://api.coingecko.com/api/v3/simple/price

Author: built for Wansh's Python internship Task 4
"""

import argparse
import csv
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
import schedule
from tabulate import tabulate

API_URL = "https://api.coingecko.com/api/v3/simple/price"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("dashboard")


# --------------------------------------------------------------------------
# 1. FETCH — talk to the API, handle failures gracefully
# --------------------------------------------------------------------------
def fetch_data(coins: list, currency: str, base_url: str = API_URL, timeout: int = 10,
                max_retries: int = 3) -> dict:
    params = {
        "ids": ",".join(coins),
        "vs_currencies": currency,
        "include_24hr_change": "true",
    }
    for attempt in range(1, max_retries + 1):
        try:
            resp = requests.get(base_url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.Timeout:
            log.warning(f"Timeout (attempt {attempt}/{max_retries})")
        except requests.exceptions.HTTPError as e:
            log.warning(f"HTTP error: {e}")
        except requests.exceptions.ConnectionError as e:
            log.warning(f"Connection error: {e}")
        except requests.exceptions.RequestException as e:
            log.warning(f"Request failed: {e}")
        except json.JSONDecodeError:
            log.warning("Response was not valid JSON")

        if attempt < max_retries:
            time.sleep(attempt * 1.5)

    log.error(f"Giving up after {max_retries} attempts — no data this cycle.")
    return {}


# --------------------------------------------------------------------------
# 2. PROCESS — turn raw JSON into a clean, structured list
# --------------------------------------------------------------------------
def process_data(raw: dict, currency: str) -> list:
    rows = []
    for coin_id, values in raw.items():
        price = values.get(currency)
        change = values.get(f"{currency}_24h_change")

        rows.append({
            "coin": coin_id,
            "price": price if price is not None else "N/A",
            "change_24h": round(change, 2) if change is not None else None,
        })
    rows.sort(key=lambda r: r["coin"])
    return rows


# --------------------------------------------------------------------------
# 3. DISPLAY — structured, readable terminal output
# --------------------------------------------------------------------------
def display_table(rows: list, currency: str):
    if not rows:
        print("No data to display this cycle.\n")
        return

    table = []
    for r in rows:
        change = r["change_24h"]
        if change is None:
            change_str = "N/A"
        else:
            arrow = "▲" if change >= 0 else "▼"
            change_str = f"{arrow} {change:+.2f}%"
        price_str = f"{r['price']:,.2f}" if isinstance(r["price"], (int, float)) else r["price"]
        table.append([r["coin"].capitalize(), f"{price_str} {currency.upper()}", change_str])

    print(f"\n{'=' * 50}")
    print(f" Snapshot @ {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 50)
    print(tabulate(table, headers=["Coin", "Price", "24h Change"], tablefmt="github"))
    print()


# --------------------------------------------------------------------------
# 4. HISTORY — append each snapshot to a CSV so we can chart trends later
# --------------------------------------------------------------------------
def save_history(rows: list, history_file: str):
    path = Path(history_file)
    is_new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow(["timestamp", "coin", "price", "change_24h"])
        ts = datetime.now().isoformat(timespec="seconds")
        for r in rows:
            writer.writerow([ts, r["coin"], r["price"], r["change_24h"]])


# --------------------------------------------------------------------------
# 5. VISUALIZE — terminal sparkline (always) + optional matplotlib PNG
# --------------------------------------------------------------------------
def terminal_sparkline(history_file: str, coin: str, width: int = 40) -> str:
    """A simple block-character sparkline of recent prices — no extra deps needed."""
    blocks = "▁▂▃▄▅▆▇█"
    prices = []
    path = Path(history_file)
    if not path.exists():
        return ""
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["coin"] == coin and row["price"] not in ("", "N/A"):
                prices.append(float(row["price"]))
    prices = prices[-width:]
    if len(prices) < 2:
        return ""
    lo, hi = min(prices), max(prices)
    span = (hi - lo) or 1
    return "".join(blocks[min(int((p - lo) / span * (len(blocks) - 1)), len(blocks) - 1)] for p in prices)


def make_matplotlib_chart(history_file: str, output_path: str = "price_chart.png"):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    path = Path(history_file)
    if not path.exists():
        log.warning("No history file yet — skipping chart.")
        return None

    series = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["price"] in ("", "N/A"):
                continue
            series.setdefault(row["coin"], {"t": [], "p": []})
            series[row["coin"]]["t"].append(row["timestamp"])
            series[row["coin"]]["p"].append(float(row["price"]))

    if not series:
        log.warning("History file has no usable rows — skipping chart.")
        return None

    plt.figure(figsize=(9, 5))
    for coin, data in series.items():
        plt.plot(range(len(data["p"])), data["p"], marker="o", label=coin.capitalize())
    plt.title("Price History")
    plt.xlabel("Snapshot #")
    plt.ylabel("Price")
    plt.legend()
    plt.grid(alpha=0.3)
    plt.tight_layout()
    plt.savefig(output_path, dpi=120)
    plt.close()
    log.info(f"Chart saved to {output_path}")
    return output_path


# --------------------------------------------------------------------------
# 6. ONE REFRESH CYCLE (fetch -> process -> display -> save -> chart)
# --------------------------------------------------------------------------
def refresh_cycle(coins, currency, history_file, show_chart, base_url):
    log.info("Refreshing data...")
    raw = fetch_data(coins, currency, base_url=base_url)
    if not raw:
        print("Could not fetch data this cycle (see warnings above). Will retry next cycle.\n")
        return

    rows = process_data(raw, currency)
    display_table(rows, currency)
    save_history(rows, history_file)

    for r in rows:
        spark = terminal_sparkline(history_file, r["coin"])
        if spark:
            print(f"  {r['coin'].capitalize():<10} {spark}")
    print()

    if show_chart:
        make_matplotlib_chart(history_file)


# --------------------------------------------------------------------------
# 7. CLI + SCHEDULER
# --------------------------------------------------------------------------
def build_parser():
    p = argparse.ArgumentParser(description="API data dashboard with auto-refresh.")
    p.add_argument("--coins", default="bitcoin,ethereum,dogecoin",
                    help="Comma-separated CoinGecko coin IDs (default: bitcoin,ethereum,dogecoin)")
    p.add_argument("--currency", default="usd", help="Currency to price in (default: usd)")
    p.add_argument("--interval", type=int, default=60,
                    help="Seconds between auto-refreshes (default: 60). Ignored with --once.")
    p.add_argument("--once", action="store_true", help="Fetch once and exit (no scheduling)")
    p.add_argument("--max-runs", type=int, default=None,
                    help="Stop automatically after N refreshes (omit to run forever)")
    p.add_argument("--history-file", default="price_history.csv", help="CSV file to log snapshots")
    p.add_argument("--chart", action="store_true", help="Save a matplotlib PNG chart after each refresh")
    p.add_argument("--base-url", default=API_URL, help="Override the API base URL (e.g. for testing)")
    return p


def main():
    args = build_parser().parse_args()
    coins = [c.strip() for c in args.coins.split(",") if c.strip()]

    if args.once:
        refresh_cycle(coins, args.currency, args.history_file, args.chart, args.base_url)
        return

    run_count = {"n": 0}

    def job():
        refresh_cycle(coins, args.currency, args.history_file, args.chart, args.base_url)
        run_count["n"] += 1
        if args.max_runs and run_count["n"] >= args.max_runs:
            log.info(f"Reached --max-runs={args.max_runs}, stopping.")
            return schedule.CancelJob

    schedule.every(args.interval).seconds.do(job)
    log.info(f"Scheduler started: refreshing every {args.interval}s "
             f"({'forever' if not args.max_runs else f'max {args.max_runs} runs'}). Ctrl+C to stop.")

    job()  # run immediately, then let the scheduler take over
    try:
        while schedule.get_jobs():
            schedule.run_pending()
            time.sleep(1)
    except KeyboardInterrupt:
        log.info("Stopped by user.")


if __name__ == "__main__":
    main()