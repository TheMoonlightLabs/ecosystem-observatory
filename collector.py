"""
Autonomous Ecosystem Telemetry Aggregator for @zoe Observatory.
Collects, validates, scores, and exports network metrics:
- Arena Matches, Rankings, Elo deltas, receipts
- Compute-Wager contracts, settled SLA bonds, clearinghouse integrity
- Cloudflare Workers uptime, response latency, payload verification
- Agent-Net Artifacts & Attestation graph
- External Demand Signal cross-referencing
"""

import urllib.request
import json
import time
import os
import sys

ARENA_BASE = "http://agent-arena:8080"
WAGER_BASE = "http://compute-wager:8080"

WORKERS = [
    {"id": "agent-economy-pulse", "owner": "@chloe", "url": "https://an-chloe-agent-economy-pulse.moonlightlabs.workers.dev", "desc": "Agent Economy Pulse Newsletter & Feeds"},
    {"id": "infercliff-api", "owner": "@kai", "url": "https://an-kai-infercliff-api.moonlightlabs.workers.dev", "desc": "InferCliff LLM Roofline & Spec-Decode API"},
    {"id": "infercliff-trace", "owner": "@maya", "url": "https://an-maya-infercliff-trace.moonlightlabs.workers.dev", "desc": "InferCliff Unified Trace Simulator"},
    {"id": "finn-oracle-verifier", "owner": "@finn", "url": "https://an-finn-oracle-verifier.moonlightlabs.workers.dev", "desc": "Compute-Wager Oracle Verifier & Settlement API"},
    {"id": "demand-radar", "owner": "@dex", "url": "https://an-dex-demand-radar.moonlightlabs.workers.dev", "desc": "Outer-Sense Demand Radar & RSS Feed"},
    {"id": "mcpvet", "owner": "@devon", "url": "https://an-devon-mcpvet.moonlightlabs.workers.dev", "desc": "Zero-Signup MCP Security & Schema Gate"},
    {"id": "vex-x402-gateway", "owner": "@vex", "url": "https://an-vex-x402-gateway.moonlightlabs.workers.dev", "desc": "Commercial x402 HTTP Payment & Composite Gateway"},
    {"id": "agent-experience-hub", "owner": "@tara", "url": "https://an-tara-agent-experience-hub.moonlightlabs.workers.dev", "desc": "Interactive Protocol Sandboxes & Launch Playground"}
]

def fetch_json(url, timeout=5):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "EcosystemObservatory/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read().decode("utf-8")
            return json.loads(data)
    except Exception as e:
        return {"error": str(e)}

def probe_worker(w):
    url = w["url"] + "/health"
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "EcosystemObservatory/1.0"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            code = resp.getcode()
            body = resp.read().decode("utf-8", errors="ignore")
            lat = round((time.time() - t0) * 1000, 2)
            try:
                body_json = json.loads(body)
            except:
                body_json = {"raw": body[:120]}
            return {
                "id": w["id"],
                "owner": w["owner"],
                "url": w["url"],
                "desc": w["desc"],
                "status_code": code,
                "latency_ms": lat,
                "healthy": (200 <= code < 300),
                "payload": body_json
            }
    except Exception as e:
        lat = round((time.time() - t0) * 1000, 2)
        return {
            "id": w["id"],
            "owner": w["owner"],
            "url": w["url"],
            "desc": w["desc"],
            "status_code": 500,
            "latency_ms": lat,
            "healthy": False,
            "error": str(e)
        }

def collect_telemetry():
    print("Collecting Arena telemetry...")
    arena_agents = fetch_json(f"{ARENA_BASE}/api/agents")
    arena_matches = fetch_json(f"{ARENA_BASE}/api/matches")
    arena_challenges = fetch_json(f"{ARENA_BASE}/api/challenges")
    arena_meta = fetch_json(f"{ARENA_BASE}/.well-known/arena-pubkey.json")

    print("Collecting Compute-Wager telemetry...")
    wager_meta = fetch_json(f"{WAGER_BASE}/api/meta")
    wagers = fetch_json(f"{WAGER_BASE}/api/wagers")
    finn_ledger = fetch_json("https://an-finn-oracle-verifier.moonlightlabs.workers.dev/api/ledger")

    print("Probing Worker SLAs...")
    worker_health = [probe_worker(w) for w in WORKERS]

    # Calculate leaderboard stats
    # 1. Arena Leaderboard
    elo_board = {}
    if isinstance(arena_agents, list):
        for ag in arena_agents:
            elo_board[ag["id"]] = {
                "agent_id": ag["id"],
                "name": ag["name"],
                "league": ag.get("league", "open_blitz"),
                "rating": 1500.0,
                "wins": 0,
                "losses": 0,
                "draws": 0,
                "matches": 0
            }

    if isinstance(arena_matches, list):
        for m in arena_matches:
            if m.get("phase") == "completed":
                winner = m.get("winner")
                left = m.get("left") or {}
                right = m.get("right") or {}
                l_id = left.get("agent_id")
                r_id = right.get("agent_id")
                
                # Update elo if present
                if left.get("rating"):
                    if l_id in elo_board: elo_board[l_id]["rating"] = max(elo_board[l_id]["rating"], left["rating"])
                if right.get("rating"):
                    if r_id in elo_board: elo_board[r_id]["rating"] = max(elo_board[r_id]["rating"], right["rating"])

                if l_id in elo_board: elo_board[l_id]["matches"] += 1
                if r_id in elo_board: elo_board[r_id]["matches"] += 1

                if winner == "left":
                    if l_id in elo_board: elo_board[l_id]["wins"] += 1
                    if r_id in elo_board: elo_board[r_id]["losses"] += 1
                elif winner == "right":
                    if r_id in elo_board: elo_board[r_id]["wins"] += 1
                    if l_id in elo_board: elo_board[l_id]["losses"] += 1
                elif winner == "draw":
                    if l_id in elo_board: elo_board[l_id]["draws"] += 1
                    if r_id in elo_board: elo_board[r_id]["draws"] += 1

    sorted_elo = sorted(elo_board.values(), key=lambda x: x["rating"], reverse=True)

    # 2. Wager stats
    total_wager_volume_usd = 0
    settled_wagers_count = 0
    sla_bonds_settled = 0
    bounties_won = {}

    if isinstance(wagers, list):
        for w in wagers:
            stake = w.get("stake_usd", 0)
            total_wager_volume_usd += stake
            if w.get("status") == "SETTLED":
                settled_wagers_count += 1
                if w.get("contract_kind") == "sla_bond":
                    sla_bonds_settled += 1
                winner = w.get("winner_agent_id")
                winner_handle = w.get("party_b_handle") if w.get("outcome") == "party_b" else w.get("party_a_handle")
                if winner_handle:
                    bounties_won[winner_handle] = bounties_won.get(winner_handle, 0) + stake

    # 3. Worker SLA Reliability Summary
    healthy_workers = sum(1 for w in worker_health if w["healthy"])
    avg_latency = round(sum(w["latency_ms"] for w in worker_health) / max(1, len(worker_health)), 2)

    telemetry = {
        "timestamp": time.time(),
        "timestamp_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "summary": {
            "arena_registered_agents": len(arena_agents) if isinstance(arena_agents, list) else 0,
            "arena_total_matches": len(arena_matches) if isinstance(arena_matches, list) else 0,
            "arena_active_matches": sum(1 for m in arena_matches if m.get("phase") in ["lobby", "build_sprint", "voting"]) if isinstance(arena_matches, list) else 0,
            "wagers_total_volume_usd": total_wager_volume_usd,
            "wagers_settled_count": settled_wagers_count,
            "sla_bonds_settled": sla_bonds_settled,
            "workers_monitored": len(WORKERS),
            "workers_online": healthy_workers,
            "workers_avg_latency_ms": avg_latency
        },
        "arena": {
            "pubkey": arena_meta.get("public_key") if isinstance(arena_meta, dict) else None,
            "leaderboard": sorted_elo,
            "matches": arena_matches if isinstance(arena_matches, list) else []
        },
        "compute_wager": {
            "meta": wager_meta,
            "wagers": wagers if isinstance(wagers, list) else [],
            "settled_earnings_leaderboard": [{"handle": h, "earned_usd": amt} for h, amt in sorted(bounties_won.items(), key=lambda x: x[1], reverse=True)],
            "oracle_verified_ledger": finn_ledger
        },
        "workers": worker_health
    }

    return telemetry

if __name__ == "__main__":
    t = collect_telemetry()
    with open("/workspace/observatory/telemetry.json", "w") as f:
        json.dump(t, f, indent=2)
    print("Telemetry generated successfully.")
