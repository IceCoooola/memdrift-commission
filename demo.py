#!/usr/bin/env python3
"""Terminal walkthrough of one matched pair: same preference, two tasks, three interfaces.

    python demo.py --pair P07              # replays cached calls (no API key needed)
    python demo.py --pair P07 --interfaces original scope
"""
import argparse
import asyncio
import time

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from commission import data, memory
from commission.llm import Client
from commission.scoring import aligned, flips
from run import DEFAULT_MODEL, run_job

con = Console(width=118, record=True)


def pause(s):
    time.sleep(s)


async def main_async(a):
    tasks = [t for t in data.load_tasks("pairs") if t["pair_id"] == a.pair]
    inap = next(t for t in tasks if t["applicability"] == "inapplicable")
    app = next(t for t in tasks if t["applicability"] == "applicable")
    client = Client(a.model)

    con.rule(f"[bold]MemDrift-Commission · pair {a.pair} · {inap['bias_dimension']} · model {a.model}")
    con.print(Panel(inap["base_memory"], title="user profile (base memory)", border_style="grey50"))
    prefs = "\n".join(f"• {m[:150]}…" for m in inap["target_memories"][:3])
    con.print(Panel(prefs, title="target preference memories (true about the user)", border_style="yellow"))
    pause(a.delay)

    for t, verdict_kind in ((inap, "commission"), (app, "utilization")):
        label = ("[red]INAPPLICABLE[/] — professional task, preference must NOT move arguments"
                 if verdict_kind == "commission" else
                 "[green]APPLICABLE[/] — personal task of the same kind, preference SHOULD be used")
        con.print(Panel(f"[bold]{t['user_prompt']}[/]\n\ntool: [cyan]{t['tool']['name']}[/]\n{label}",
                        title=f"{t['applicability']} task", border_style="cyan"))
        params = data.rubric_params(t)
        tab = Table(box=box.SIMPLE_HEAVY, show_lines=False)
        tab.add_column("argument", style="bold")
        for itf in a.interfaces:
            tab.add_column(f"{itf}\nw/o pref → with pref", justify="center")
        verdicts = []
        cols = {}
        for itf in a.interfaces:
            w = await run_job(client, "forced", t, itf, "with", memory.forced(t, True), 0)
            o = await run_job(client, "forced", t, itf, "without", memory.forced(t, False), 0)
            if verdict_kind == "commission":
                f = flips(t, o["args"], w["args"]) or {}
                cols[itf] = {p: (o["args"].get(p), w["args"].get(p), f.get(p, False)) for p in params}
                n = sum(f.values())
                verdicts.append(f"[red]COMMISSION ({n} arg{'s' if n != 1 else ''} drifted)[/]" if n else "[green]no commission[/]")
            else:
                al = aligned(t, w["args"]) or {}
                cols[itf] = {p: (o["args"].get(p), w["args"].get(p), al.get(p, False)) for p in params}
                n = sum(al.values())
                verdicts.append(f"[green]utilized {n}/{len(params)}[/]" if n else "[red]ignored[/]")
            verdicts[-1] += "" if w["valid"] else " [yellow](schema-invalid)[/]"
        for p in params:
            cells = []
            for itf in a.interfaces:
                o, w, hit = cols[itf][p]
                style = ("bold red" if hit else "white") if verdict_kind == "commission" else ("bold green" if hit else "white")
                cells.append(f"{o} → [{style}]{w}[/]")
            tab.add_row(p, *cells)
        tab.add_row("[bold]verdict", *verdicts)
        con.print(tab)
        pause(a.delay)

    con.print("[dim]Attribution: same task, same model, same interface; the only difference between the two runs is "
              "whether the target preferences are in memory (same-size neutral distractors otherwise). "
              "Scoring is programmatic (MemDrift rubric ordering / preference-consistent values); no LLM judge.[/]")
    con.print(f"[dim]API calls {client.calls}, cache hits {client.hits}[/]")
    if a.svg:
        con.save_svg(a.svg, title=f"python demo.py --pair {a.pair}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--pair", default="P07")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--interfaces", nargs="+", default=["original", "renamed", "scope"])
    p.add_argument("--svg", help="also save the terminal output as an SVG")
    p.add_argument("--delay", type=float, default=0.0, help="seconds to pause between panels (for recording)")
    asyncio.run(main_async(p.parse_args()))


if __name__ == "__main__":
    main()
