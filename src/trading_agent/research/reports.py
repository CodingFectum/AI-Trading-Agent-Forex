"""Human-readable reports and optional evidence-constrained AI annotations."""
import json
from typing import Literal
from pydantic import BaseModel
from .datasets import fingerprint


def markdown(experiment):
    report=experiment.get("report")
    if not report: raise ValueError("Experiment has no completed report")
    lines=[f"# Research experiment {experiment['id']}", "",f"Status: {experiment['status']}",
           f"Dataset: {report['dataset_id']}",f"Configuration: {report['configuration_fingerprint']}",
           f"Classification: {report['qualification']}", "", "## Configuration",
           "```json",json.dumps(experiment["spec"],indent=2,sort_keys=True),"```",
           "", "## Out-of-sample aggregate", "```json",
           json.dumps(report["aggregate"],indent=2,sort_keys=True),"```",
           "", "## Windows"]
    for i,w in enumerate(report["windows"]):
        lines.extend([f"### Window {i}",f"Selected: {w['selected']}",
                      "```json",json.dumps(w.get("result",{}).get("metrics",{}),indent=2),"```",
                      "Cost stress", "```json",json.dumps(w.get("cost_stress",{}),indent=2),"```"])
    for key in ("dataset_quality","provenance","configuration_versions","groups","comparison_summary",
                "return_correlations","shared_evidence","parameter_sensitivity","statistical_tests",
                "qualification_rules","multiple_testing","selection","limitations"):
        lines.extend([f"## {key.replace('_',' ').title()}","```json",
                      json.dumps(report[key],indent=2,sort_keys=True),"```"])
    lines.extend(["## Traceability","The JSON report includes trades, ledger, events, equity and signal diagnostics.",
                  "Research classification does not authorize live trading."])
    return "\n".join(lines)+"\n"


class Observation(BaseModel):
    category: Literal["sample_size","drawdown","cost_sensitivity","window_stability","uncertainty"]
    evidence: Literal["aggregate.trades","aggregate.max_drawdown","windows","multiple_testing"]


class Annotation(BaseModel):
    observations: list[Observation]


def annotate(store, ident, *, model, timeout=30):
    """Optional local Ollama annotation of completed results only. No write access to results."""
    from trading_agent.replay.ollama import post_chat
    job=store.get(ident)
    if job["status"]!="COMPLETED": raise ValueError("Only completed experiments can be annotated")
    r=job["report"]
    # No raw candles, prompts, or optimizer access. Limit output to evidence-linked categories.
    evidence={"aggregate.trades":r["aggregate"]["trades"],
              "aggregate.max_drawdown":r["aggregate"]["max_drawdown"],
              "windows":[w.get("result",{}).get("metrics",{}) for w in r["windows"]],
              "multiple_testing":r["multiple_testing"]}
    schema=Annotation.model_json_schema()
    payload={"model":model,"stream":False,"think":False,"format":schema,
             "options":{"temperature":0},"messages":[{"role":"user","content":
                "Select relevant observation categories with supporting evidence keys. Return JSON only. "
                +json.dumps(evidence,sort_keys=True)}]}
    response=post_chat("http://127.0.0.1:11434/api/chat",payload,timeout)
    result=Annotation.model_validate_json(response["message"]["content"])
    allowed={"sample_size":"aggregate.trades","drawdown":"aggregate.max_drawdown",
             "cost_sensitivity":"windows","window_stability":"windows","uncertainty":"multiple_testing"}
    if any(allowed[o.category]!=o.evidence for o in result.observations):
        raise ValueError("Unsupported evidence reference")
    note={"model":model,"observations":[o.model_dump() for o in result.observations],
          "report_fingerprint":fingerprint(r),"requires_independent_validation":True}
    store.note(ident,"AI_ANNOTATION",note)
    return note
