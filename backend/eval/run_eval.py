"""
Evaluation Runner for Telemachus Multi-Agent Energy Intelligence System.
Runs benchmark questions from questions.yaml, validates ground-truth numbers from DuckDB,
and evaluates agent routing, synthesis quality, and model execution.
"""

import os
import sys
import yaml
import json
import argparse
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List

# Add backend directory to sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.append(str(BACKEND_DIR))

from database import get_connection
from orchestrator import Orchestrator


def load_questions(questions_path: Path) -> List[Dict[str, Any]]:
    with open(questions_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data.get("questions", [])


def run_dry_run(questions: List[Dict[str, Any]]):
    """Executes all reference SQL queries without invoking any LLM APIs."""
    print("=" * 70)
    print("RUNNING DRY-RUN: VALIDATING REFERENCE SQL QUERIES ON DUCKDB")
    print("=" * 70)
    conn = get_connection(read_only=True)
    all_passed = True

    for q in questions:
        sql = q.get("reference_sql", "").strip()
        qid = q["id"]
        qtext = q["question"]
        if not sql:
            print(f"[{qid:02d}] (Docs / Boundary question, no reference SQL)")
            continue

        try:
            res = conn.execute(sql).fetchall()
            print(f"[{qid:02d}] ✓ PASS — {qtext[:50]}...")
            print(f"     Rows: {len(res)} | Sample: {res[:2]}")
        except Exception as e:
            print(f"[{qid:02d}] ✗ FAIL: {e}")
            all_passed = False

    conn.close()
    print("=" * 70)
    if all_passed:
        print("ALL REFERENCE SQL QUERIES EXECUTED SUCCESSFULLY ON DUCKDB!")
    else:
        print("SOME REFERENCE SQL QUERIES ENCOUNTERED ERRORS.")
    print("=" * 70)


def evaluate_response(q: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    """Scores an individual agent response against rubric and expected entities."""
    response_text = result.get("response", "")
    expected_entities = q.get("expected_entities", [])
    expected_route = q.get("expected_route", "data")
    sql_queries = result.get("sql_queries", [])
    sources = result.get("sources", [])

    # 1. Status check
    status_pass = result.get("status") == "success" and "Clarification required" not in response_text

    # 2. Routing check
    has_data = len(sql_queries) > 0 or result.get("data_rows", 0) > 0
    has_docs = len(sources) > 0

    route_pass = True
    if expected_route == "data" and not has_data and q.get("reference_sql"):
        route_pass = False
    elif expected_route == "docs" and not has_docs:
        route_pass = False
    elif expected_route == "both" and (not has_data or not has_docs):
        route_pass = False

    # 3. Entity check
    matched_entities = []
    missing_entities = []
    for ent in expected_entities:
        if ent.lower() in response_text.lower():
            matched_entities.append(ent)
        else:
            missing_entities.append(ent)

    entity_pass = len(missing_entities) == 0

    # 4. Overall score
    score = 0
    if status_pass:
        score += 40
    if route_pass:
        score += 30
    if entity_pass:
        score += 30
    elif len(matched_entities) > 0:
        score += int(30 * (len(matched_entities) / len(expected_entities)))

    return {
        "score": score,
        "status_pass": status_pass,
        "route_pass": route_pass,
        "entity_pass": entity_pass,
        "matched_entities": matched_entities,
        "missing_entities": missing_entities
    }


def main():
    parser = argparse.ArgumentParser(description="Telemachus Agent Evaluation Runner")
    parser.add_argument("--dry-run", action="store_true", help="Run only reference SQL against DuckDB (no LLM calls)")
    parser.add_argument("--only", type=str, default=None, help="Comma-separated IDs of questions to run (e.g. 1,2,5)")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of questions to evaluate")
    args = parser.parse_args()

    eval_dir = Path(__file__).resolve().parent
    questions_file = eval_dir / "questions.yaml"
    results_dir = eval_dir / "results"
    try:
        results_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        results_dir = Path("/tmp")

    questions = load_questions(questions_file)

    if args.only:
        selected_ids = [int(x.strip()) for x in args.only.split(",") if x.strip()]
        questions = [q for q in questions if q["id"] in selected_ids]

    if args.limit:
        questions = questions[:args.limit]

    if args.dry_run:
        run_dry_run(questions)
        return

    print("=" * 80)
    print(f"STARTING TELEMACHUS BENCHMARK EVALUATION ({len(questions)} QUESTIONS)")
    print("=" * 80)

    orchestrator = Orchestrator()
    eval_records = []
    total_score = 0

    for idx, q in enumerate(questions):
        qid = q["id"]
        qtext = q["question"]
        history = q.get("history")

        print(f"\n[{idx+1}/{len(questions)}] Q{qid:02d}: '{qtext}'")
        start_time = datetime.now()

        try:
            result = orchestrator.process_query(qtext, history=history, return_details=True)
            elapsed_sec = round((datetime.now() - start_time).total_seconds(), 2)

            eval_res = evaluate_response(q, result)
            total_score += eval_res["score"]

            models_used = result.get("models_used", {})
            record = {
                "id": qid,
                "question": qtext,
                "score": eval_res["score"],
                "elapsed_sec": elapsed_sec,
                "status_pass": eval_res["status_pass"],
                "route_pass": eval_res["route_pass"],
                "entity_pass": eval_res["entity_pass"],
                "matched_entities": eval_res["matched_entities"],
                "missing_entities": eval_res["missing_entities"],
                "models_used": models_used,
                "response": result.get("response", ""),
                "sql_queries": result.get("sql_queries", []),
                "data_rows": result.get("data_rows", 0),
                "sources_count": len(result.get("sources", []))
            }
            eval_records.append(record)

            status_mark = "✓" if eval_res["score"] >= 80 else ("~" if eval_res["score"] >= 50 else "✗")
            print(f"--> Score: {eval_res['score']}/100 [{status_mark}] ({elapsed_sec}s) | Models: {models_used}")
            if eval_res["missing_entities"]:
                print(f"    Missing entities: {eval_res['missing_entities']}")

        except Exception as e:
            print(f"--> ERROR evaluating Q{qid}: {e}")
            eval_records.append({
                "id": qid,
                "question": qtext,
                "score": 0,
                "error": str(e)
            })

    # Summary table
    avg_score = round(total_score / len(questions), 1) if questions else 0
    print("\n" + "=" * 80)
    print("EVALUATION SUMMARY SCORECARD")
    print("=" * 80)
    print(f"{'ID':<4} | {'Score':<6} | {'Route':<6} | {'Time(s)':<8} | {'Question':<45}")
    print("-" * 80)
    for rec in eval_records:
        score_val = rec.get("score", 0)
        route_mark = "PASS" if rec.get("route_pass") else "FAIL"
        time_val = rec.get("elapsed_sec", 0.0)
        q_short = rec["question"][:42] + "..." if len(rec["question"]) > 45 else rec["question"]
        print(f"Q{rec['id']:<3} | {score_val:<6} | {route_mark:<6} | {time_val:<8} | {q_short:<45}")

    print("-" * 80)
    print(f"FINAL AVERAGE BENCHMARK SCORE: {avg_score} / 100")
    print("=" * 80)

    # Save timestamped results
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_file = results_dir / f"eval_results_{timestamp}.json"
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump({
            "timestamp": timestamp,
            "average_score": avg_score,
            "total_questions": len(questions),
            "results": eval_records
        }, f, indent=2)

    print(f"Results saved to: {output_file}")


if __name__ == "__main__":
    main()
