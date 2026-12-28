"""Optional RAGAS faithfulness evaluator; needs an evaluator LLM and a labeled dataset.

Pass a JSONL file whose rows have user_input, response, and retrieved_contexts.
Configure a supported evaluator LLM for your installed RAGAS version before running.
"""
import json
import sys


def main():
    from datasets import Dataset
    from ragas import evaluate
    from ragas.metrics import faithfulness
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python evals/ragas_faithfulness.py evals/your_cases.jsonl")
    with open(sys.argv[1]) as file:
        rows = [json.loads(line) for line in file if line.strip()]
    if not rows:
        raise SystemExit("Evaluation dataset is empty")
    for row in rows:
        if not {"user_input", "response", "retrieved_contexts"} <= row.keys():
            raise SystemExit("Each row needs user_input, response, retrieved_contexts")
    print(evaluate(Dataset.from_list(rows), metrics=[faithfulness]))


if __name__ == "__main__":
    main()
