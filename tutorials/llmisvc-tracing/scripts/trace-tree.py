#!/usr/bin/env python3
"""Print a trace from Tempo (JSON on stdin) as a tree: one line per span.

Usage: kubectl get --raw <tempo>/api/traces/<trace id> | python3 scripts/trace-tree.py [option]
  --count        print only how many spans each service sent, by span name
  --parents      print only which span each kind of span hangs under
  --attrs NAME   also print the attributes of the spans called NAME
  --depth N      leave out spans deeper than N levels
"""
import base64
import collections
import json
import sys

args = sys.argv[1:]
count_only = "--count" in args
attrs_of = args[args.index("--attrs") + 1] if "--attrs" in args else None
max_depth = int(args[args.index("--depth") + 1]) if "--depth" in args else 99

try:
    data = json.load(sys.stdin)
except ValueError:
    sys.exit("Tempo has no such trace (yet)")

spans = []
for batch in data.get("batches", []):
    service = "?"
    for attr in batch["resource"]["attributes"]:
        if attr["key"] == "service.name":
            service = attr["value"]["stringValue"]
    for scope in batch.get("scopeSpans", []):
        for span in scope["spans"]:
            span["service"] = service
            span["start"] = int(span["startTimeUnixNano"])
            span["ms"] = (int(span["endTimeUnixNano"]) - span["start"]) / 1e6
            # Envoy's names are long: keep what tells the spans apart.
            span["short"] = (span["name"].replace("async envoy.service.ext_proc.v3.", "")
                             .replace(" egress", "").split(" httproute/")[0])
            spans.append(span)

if not spans:
    sys.exit("no spans in this trace (yet)")

if count_only:
    counts = collections.Counter((s["service"], s["short"]) for s in spans)
    for (service, name), n in sorted(counts.items()):
        print(f"{n:3d}  {service:32s} {name}")
    print(f"{len(spans):3d}  spans in all")
    sys.exit(0)

spans.sort(key=lambda s: s["start"])
by_id = {s["spanId"]: s for s in spans}
t0 = spans[0]["start"]


def depth(span):
    d = 0
    while span.get("parentSpanId") in by_id:
        span = by_id[span["parentSpanId"]]
        d += 1
    return d


def span_id_hex(value):
    """Tempo prints span IDs in base64; traceparent has them in hex."""
    return base64.b64decode(value).hex()


if "--parents" in args:
    lines = collections.Counter()
    for s in spans:
        parent = by_id.get(s.get("parentSpanId"))
        if parent:
            above = f"{parent['short']} [{parent['service']}]"
        else:
            above = f"span {span_id_hex(s['parentSpanId'])}, not in this trace" if s.get("parentSpanId") else "nothing: it is the root"
        lines[f"{s['short']} [{s['service']}]  <-  {above}"] += 1
    for line, n in sorted(lines.items()):
        print(f"{n:3d}  {line}")
    sys.exit(0)

print(f"{'start':>9s} {'took':>10s}  span [service]")
for s in spans:
    if depth(s) > max_depth:
        continue
    print(f"{(s['start'] - t0) / 1e6:7.1f}ms {s['ms']:8.1f}ms  {'  ' * depth(s)}{s['short']} [{s['service']}]")
    if attrs_of and s["short"] == attrs_of:
        for attr in s.get("attributes", []):
            value = next(iter(attr["value"].values()))
            print(f"{'':22s}{attr['key']} = {value}")
