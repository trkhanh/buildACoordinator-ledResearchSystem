import argparse

from .coordinator import coordinate

ADOPTION_QUESTION = (
    "Should a mid-sized software company adopt AI coding assistants for "
    "engineering teams in the next 12 months?"
)
DEFINITION_QUESTION = "What is an AI coding assistant?"
SECURITY_QUESTION = "What are the data privacy and IP compliance risks of AI coding assistants?"


def run_one(label: str, query: str, omit=None, log_file=None):
    print("\n" + "#" * 80)
    print(f"# {label}")
    print(f"# Query: {query}")
    print("#" * 80)
    output = coordinate(query, omit_agents=omit, log_path=log_file)
    print("\n" + "=" * 80)
    print(f"FINAL ANSWER — {label}")
    print("=" * 80)
    print(output["final_answer"])
    return output


def main():
    parser = argparse.ArgumentParser(description="Coordinator-led research system (DeepSeek-backed)")
    parser.add_argument(
        "--mode",
        choices=["adoption", "definition", "security", "milestone"],
        default="milestone",
        help=(
            "adoption: full adoption question. "
            "definition: simple definitional question (tests single-agent routing). "
            "security: security-only question (tests narrow routing). "
            "milestone: run the adoption question twice — once with security "
            "intentionally omitted to verify gap detection, then normally."
        ),
    )
    parser.add_argument("--query", default=None, help="Override the built-in query for the chosen mode.")
    args = parser.parse_args()

    if args.mode == "definition":
        run_one("SIMPLE DEFINITION QUESTION", args.query or DEFINITION_QUESTION, log_file="delegation_log_definition.json")
    elif args.mode == "security":
        run_one("SECURITY-ONLY QUESTION", args.query or SECURITY_QUESTION, log_file="delegation_log_security.json")
    elif args.mode == "adoption":
        run_one("FULL ADOPTION QUESTION", args.query or ADOPTION_QUESTION, log_file="delegation_log_adoption.json")
    else:
        run_one(
            "MILESTONE — security intentionally omitted (expect gap detection + follow-up)",
            args.query or ADOPTION_QUESTION,
            omit=["security"],
            log_file="delegation_log_milestone_gap.json",
        )
        run_one(
            "FULL RUN — all specialists invoked",
            args.query or ADOPTION_QUESTION,
            log_file="delegation_log_milestone_full.json",
        )


if __name__ == "__main__":
    main()
