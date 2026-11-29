"""Synthetic stand-in for enrichment.py, used by the Desktop server tests.

FAKE_ENRICH_MODE: normal (default) | slow | mutate | print | raise
"""
import os
import time


def enrich_items(items):
    mode = os.environ.get("FAKE_ENRICH_MODE", "normal")
    if mode == "raise":
        raise RuntimeError("synthetic failure")
    if mode == "slow":
        time.sleep(float(os.environ.get("FAKE_ENRICH_SECONDS", "3")))
    if mode == "print":
        print("stray output that must not reach the protocol stream")
    out = []
    for item in items:
        row = dict(item)
        if mode == "mutate":
            row["style"] = "CHANGED"
        row["retailer"] = "Synthetic Retailer" if item.get("style") else ""
        row["retailer_product_url"] = ("https://retailer.example/p/" + item["style"].lower()) if item.get("style") else ""
        row["catalog_match_status"] = "style_match" if item.get("style") else "no_style"
        row["identifier_provenance"] = "synthetic"
        out.append(row)
    return out
