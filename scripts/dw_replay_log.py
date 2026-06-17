import argparse
import json
import random
from collections.abc import Sequence
import os

from saged.benchmarks.discovery_world import replay_log, GateConfig


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for replaying human logs."""

    # for default sourceLog dir, take the folder with the most recent timestamp in logs/
    logs_dir = "./logs"
    default_source_log_dir = None
    if os.path.exists(logs_dir) and os.path.isdir(logs_dir):
        subdirs = [d for d in os.listdir(logs_dir) if os.path.isdir(os.path.join(logs_dir, d))]
        if subdirs:
            latest_subdir = max(subdirs, key=lambda d: os.path.getmtime(os.path.join(logs_dir, d)))
            default_source_log_dir = os.path.join(logs_dir, latest_subdir)
        else:
            print(
                f"No subdirectories found in {logs_dir}. make sure to specify --sourceLog explicitly."
            )
    else:
        print(f"{logs_dir} does not exist. make sure to specify --sourceLog explicitly.")

    parser = argparse.ArgumentParser(
        description=(
            "Replay a DiscoveryWorld human playlog as agent actions "
            "and emit agent-style interaction logs."
        ),
    )
    parser.add_argument(
        "--sourceType",
        choices=["user", "agent"],
        default="user",
        help=("Type of source log: 'user' or 'agent'. (default: 'user')"),
    )
    parser.add_argument(
        "--sourceLog",
        type=str,
        # required=True,
        default=default_source_log_dir,
        help="Path to playlog JSON file or directory.",
    )
    parser.add_argument(
        "--kg",
        action="store_true",
        help="Whether to encode observations and actions to a Neo4j KG during replay.",
    )
    parser.add_argument(
        "--video",
        action="store_true",
        help="Record video during replay.",
    )
    parser.add_argument(
        "--outputDir",
        type=str,
        default="./outputs/dw_test/replay_logs",
        help="Output directory for logs and videos.",
    )
    parser.add_argument(
        "--replayAgentIdx",
        type=int,
        default=0,
        help="Which API agent index to execute replayed actions on.",
    )
    parser.add_argument(
        "--agentUuid",
        type=int,
        default=None,
        help="Explicit source agent UUID from human log. Auto-selected if not provided.",
    )
    parser.add_argument(
        "--numSteps",
        type=int,
        default=None,
        help="Cap on number of actions to replay (default: all).",
    )
    parser.add_argument(
        "--threadId",
        type=int,
        default=random.randint(1, 1_000_000),
        help="Thread ID for the DWAPI instance.",
    )
    parser.add_argument(
        "--logChunkSteps",
        type=int,
        default=50,
        help="Number of steps per log chunk.",
    )
    parser.add_argument(
        "--logCompress",
        action="store_true",
        help="Compress log files.",
    )
    parser.add_argument(
        "--gateConfig",
        type=str,
        default=None,
        help="Path to a JSON file with GateConfig (action_gate / observation_gate).",
    )
    parser.add_argument(
        "--kg_uri",
        type=str,
        default=None,
        help="URI for Neo4j KG (if --kg is set). Overrides environment variable NEO4J_URI.",
    )
    parser.add_argument(
        "--kg_user",
        type=str,
        default=None,
        help="Username for Neo4j KG (if --kg is set). Overrides environment variable NEO4J_USER.",
    )
    parser.add_argument(
        "--kg_password",
        type=str,
        default=None,
        help="Password for Neo4j KG (if --kg is set). Overrides environment variable NEO4J_PASSWORD.",
    )
    parser.add_argument(
        "--kg_database",
        type=str,
        default=None,
        help="Database name for Neo4j KG (if --kg is set). Overrides environment variable NEO4J_DATABASE.",
    )

    args = parser.parse_args(argv)

    gate_config = None
    if args.gateConfig:
        with open(args.gateConfig, "r") as f:
            gate_config = GateConfig.from_dict(json.load(f))
        print(f"Loaded GateConfig from {args.gateConfig}")

    # connect to a Neo4j instance if --kg is set
    kg = None
    if args.kg:
        from saged.knowledge_graph.graph_store import Neo4jGraphStore
        from saged.knowledge_graph.kg_dw_interface import ensure_schema
        from dotenv import load_dotenv

        load_dotenv()
        uri = args.kg_uri or os.getenv("NEO4J_URI", "bolt://localhost:7687")
        user = args.kg_user or os.getenv("NEO4J_USER", "neo4j")
        pwd = args.kg_password or os.getenv("NEO4J_PASSWORD", "neo4j_password")
        neo4j_db = args.kg_database or os.getenv("NEO4J_DATABASE", "neo4j")
        kg = Neo4jGraphStore(uri, auth=(user, pwd), database=neo4j_db)
        kg.clear()  # Clear existing KG data before replay
        ensure_schema(kg)  # Ensure the necessary schema is in place

    summary, actions_seq, _ = replay_log(
        source_log_path=args.sourceLog,
        source_type=args.sourceType,
        replay_agent_idx=args.replayAgentIdx,
        agent_uuid=args.agentUuid,
        num_steps=args.numSteps,
        thread_id=args.threadId,
        output_dir=args.outputDir,
        log_chunk_steps=args.logChunkSteps,
        log_compress=args.logCompress,
        video=args.video,
        gate_config=gate_config,
        kg=kg,
    )

    print("\n" + json.dumps(summary, indent=2, sort_keys=True))
    print(f"Replay logs and video (if enabled) saved to: {args.outputDir}")
    print(f"actions_seq saved to: {summary['actionsSeqPath']}")

    if kg is not None:
        kg.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
