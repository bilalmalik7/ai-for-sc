# example testbed for dw-api and agents DWAPI usage src/saged/benchmarks/discovery_world/dw_api.py

from collections.abc import Sequence
import os
import json
import time
import random
import argparse

from saged.benchmarks import DWEnvAPI
from saged.benchmarks.discovery_world import sel_random_valid_action
from saged.benchmarks.discovery_world import GateConfig
from discoveryworld.ScenarioMaker import (
    ScenarioMaker,
    SCENARIOS,
    SCENARIO_NAMES,
    SCENARIO_INFOS,
    SCENARIO_DIFFICULTY_OPTIONS,
    getInternalScenarioName,
)

from initial_experiment_runner import run_experiment

import logging

logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)


# region main
def main(argv: Sequence[str] | None = None) -> int:
    # Randomly generate a thread ID, in case one isn't specified
    rThread = random.Random()
    rThread.seed(int(time.time()))
    randomThreadId = rThread.randint(1, 10000000)

    parser = argparse.ArgumentParser(description="Play DiscoveryWorld using Random Baseline Agent.")
    parser.add_argument("--scenario", choices=SCENARIO_NAMES, default=None)
    parser.add_argument("--difficulty", choices=SCENARIO_DIFFICULTY_OPTIONS.values(), default=None)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--numSteps", type=int, default=25)
    parser.add_argument(
        "--numAgents", type=int, default=1, help="Number of agents to run in parallel"
    )
    parser.add_argument("--runall", action="store_true", help="Run all scenarios with random agent")
    parser.add_argument("--video", action="store_true", help="Export video of agent actions")
    parser.add_argument("--threadId", type=int, default=randomThreadId)
    parser.add_argument(
        "--outputDir", type=str, default="./outputs/dw_test", help="Directory to save output files"
    )

    parser.add_argument(
        "--loggingLevel",
        choices="DEBUG INFO WARNING ERROR CRITICAL".split(),
        default="INFO",
        help="Logging level for the script.",
    )

    parser.add_argument(
        "--logChunkSteps", type=int, default=25, help="Number of steps per log chunk file"
    )
    parser.add_argument(
        "--logCompress", action="store_true", help="Whether to zip compress log chunk files"
    )
    parser.add_argument(
        "--logEnable",
        action="store_true",
        help="Whether to enable logging of interaction data (chunked JSON files)",
    )
    parser.add_argument(
        "--logIndent",
        type=int,
        default=None,
        help="Number of spaces to indent JSON in log chunk files (default: None, no indentation)",
    )
    parser.add_argument(
        "--gateConfig",
        type=str,
        default=None,
        help="Path to a JSON file with GateConfig (action_gate / observation_gate)",
    )

    args = parser.parse_args(argv)

    logger.setLevel(getattr(logging, args.loggingLevel))

    # Load optional gating config
    gate_config = None
    if args.gateConfig:
        with open(args.gateConfig, "r") as f:
            gate_config = GateConfig.from_dict(json.load(f))
        logger.debug(f"Loaded GateConfig from {args.gateConfig}")

    logger.debug("Using Thread ID: " + str(args.threadId))
    logger.debug("This can be specified with the '--threadId' argument.")
    time.sleep(1)

    dateStr = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime())

    # NOTE define action selection function here
    # simple random selection
    agent_name = "RandomValidAgent"
    sel_action_fn = lambda agentIdx, observation, feedback, **kwargs: sel_random_valid_action(
        observation, **kwargs
    )
    sel_acion_kwargs = {}

    # region single scenario
    if args.runall == False:
        # api instance
        api = DWEnvAPI(threadID=args.threadId, gate_config=gate_config)

        # Run a single scenario.
        # Check the scenario and difficulty
        if args.scenario == None:
            logger.debug("Error: Must specify a scenario (or use --runall to run all scenarios).")
            logger.debug("Available scenarios: " + str(SCENARIO_NAMES))

        if args.difficulty == None:
            logger.debug("Error: Must specify a difficulty.")
            logger.debug("Available difficulties: " + str(SCENARIO_DIFFICULTY_OPTIONS))

        # Get the internal scenario name
        internalScenarioName = getInternalScenarioName(args.scenario, args.difficulty)

        if internalScenarioName == None:
            logger.debug(
                "Error: Could not find internal scenario name for scenario '"
                + args.scenario
                + "' and difficulty '"
                + args.difficulty
                + "'."
            )
            logger.debug("Available scenarios: " + str(SCENARIO_NAMES))
            logger.debug("Available difficulties: " + str(SCENARIO_DIFFICULTY_OPTIONS))

        num_agents = int(args.numAgents)
        if args.scenario in ["Tutorial", "Lost in Translation"]:
            num_agents = 1

        # Load the scenario
        success = api.load_scenario(
            scenario=args.scenario,
            difficulty=args.difficulty,
            seed=args.seed,
            num_user_agents=num_agents,
        )

        num_agents_ui_created = len(api.get_api_agents_ids())

        if num_agents != num_agents_ui_created:
            logger.debug(
                f"Warning: Requested numApiAgents={num_agents}, but {num_agents_ui_created} agents were created in the UI."
            )

        if success == False:
            logger.debug(
                "Error: Could not load scenario '"
                + args.scenario
                + "' with difficulty '"
                + args.difficulty
                + "'."
            )
            raise Exception("Could not load scenario.")

        # NOTE add scenario or run specific parameters to sel_acion_kwargs if needed
        sel_acion_kwargs.update(
            {
                "possible_actions_desc": api.get_known_actions_desc(),
                "teleport_locations": api.get_teleport_locations(),
            }
        )

        dirnameOut = (
            "output_"
            + agent_name
            + "."
            + args.scenario
            + "-"
            + args.difficulty
            + "-s"
            + str(args.seed)
            + "-thread"
            + str(args.threadId)
            + "-nAgents"
            + str(args.numAgents)
            + "."
            + dateStr
        ).replace(" ", "_")

        dirnameOut = os.path.join(args.outputDir, dirnameOut)
        os.makedirs(dirnameOut, exist_ok=True)

        run_summary, actions_and_feedback = run_experiment(
            api=api,
            sel_action_fn=sel_action_fn,
            sel_action_kwargs=sel_acion_kwargs,
            num_steps=args.numSteps,
            export_video=args.video,
            dir_nameOut=dirnameOut,
            log_chunk_steps=args.logChunkSteps,
            log_compress=args.logCompress,
            log_enabled=args.logEnable,
        )
        run_summary.update(
            {
                "scenarioName": args.scenario,
                "difficulty": args.difficulty,
                "seed": args.seed,
                "threadId": api._api.THREAD_ID,
            }
        )
        logger.debug("run summary: ")
        logger.debug(json.dumps(run_summary, indent=4, sort_keys=True))

        scenario_summary_file = os.path.join(dirnameOut, "summary.json")
        with open(scenario_summary_file, "w") as f:
            json.dump(run_summary, f, indent=4, sort_keys=True)
        with open(os.path.join(dirnameOut, "actions_and_feedbacks.json"), "w") as f:
            json.dump(actions_and_feedback, f, indent=4, sort_keys=True)

        logger.info(f"Experiment logs and video (if enabled) saved to: {dirnameOut}")
    # region all scenarios
    else:
        # Run all scenarios with all difficulties
        runall_dir = (
            "runall."
            + "output_"
            + agent_name
            + "-s"
            + str(args.seed)
            + "-thread"
            + str(args.threadId)
            + "-nAgents"
            + str(args.numAgents)
            + "."
            + dateStr
        ).replace(" ", "_")

        runall_dir = os.path.join(args.outputDir, runall_dir)
        os.makedirs(runall_dir, exist_ok=True)

        runall_results = {"runs": [], "errors": []}

        for scenario_name in SCENARIO_NAMES:
            for difficulty in SCENARIO_INFOS[scenario_name]["difficulty"]:
                logger.debug("=" * 60)
                logger.debug(f"Running scenario: {scenario_name} | difficulty: {difficulty}")
                logger.debug("=" * 60)

                scenario_dir = (
                    "output_"
                    + agent_name
                    + "."
                    + scenario_name
                    + "-"
                    + difficulty
                    + "-s"
                    + str(args.seed)
                    + "-thread"
                    + str(args.threadId)
                    + "-nAgents"
                    + str(args.numAgents)
                    + "."
                    + dateStr
                ).replace(" ", "_")
                scenario_dir = os.path.join(runall_dir, scenario_dir)
                os.makedirs(scenario_dir, exist_ok=True)

                try:
                    # Create a fresh API instance for each scenario
                    api = DWEnvAPI(threadID=args.threadId, gate_config=gate_config)
                    num_agents = int(args.numAgents)

                    if scenario_name in ["Tutorial", "Lost in Translation"]:
                        num_agents = 1

                    success = api.load_scenario(
                        scenario=scenario_name,
                        difficulty=difficulty,
                        seed=int(args.seed),
                        num_user_agents=num_agents,
                    )
                    num_agents_ui_created = len(api.get_api_agents_ids())

                    if num_agents != num_agents_ui_created:
                        logger.debug(
                            f"Warning: Requested numApiAgents={num_agents}, but {num_agents_ui_created} agents were created in the UI."
                        )

                    if not success:
                        raise RuntimeError(
                            f"Could not load scenario '{scenario_name}' with difficulty '{difficulty}'."
                        )
                    # NOTE add scenario or run specific parameters to sel_acion_kwargs if needed
                    sel_acion_kwargs.update(
                        {
                            "possible_actions_desc": api.get_known_actions_desc(),
                            "teleport_locations": api.get_teleport_locations(),
                        }
                    )

                    run_summary, actions_and_feedback = run_experiment(
                        api=api,
                        sel_action_fn=sel_action_fn,
                        sel_action_kwargs=sel_acion_kwargs,
                        num_steps=args.numSteps,
                        export_video=args.video,
                        dir_nameOut=scenario_dir,
                        log_chunk_steps=args.logChunkSteps,
                        log_compress=args.logCompress,
                        log_enabled=args.logEnable,
                    )

                    # Save per-scenario summary
                    run_summary.update(
                        {
                            "scenarioName": scenario_name,
                            "difficulty": difficulty,
                            "seed": args.seed,
                            "threadId": api._api.THREAD_ID,
                        }
                    )
                    scenario_summary_file = os.path.join(scenario_dir, "summary.json")
                    with open(scenario_summary_file, "w") as f:
                        json.dump(run_summary, f, indent=4, sort_keys=True)
                    with open(os.path.join(scenario_dir, "actions_and_feedbacks.json"), "w") as f:
                        json.dump(actions_and_feedback, f, indent=4, sort_keys=True)

                    runall_results["runs"].append(
                        {
                            "agentName": agent_name,
                            "scenarioName": scenario_name,
                            "difficulty": difficulty,
                            "seed": args.seed,
                            "threadId": args.threadId,
                            "outputDir": scenario_dir,
                            "runSummary": run_summary,
                        }
                    )

                    logger.debug(f"Completed: {scenario_name} ({difficulty})")
                    logger.debug(json.dumps(run_summary, indent=4, sort_keys=True))

                except Exception as e:
                    logger.error(f"Error running scenario '{scenario_name}' ({difficulty}): {e}")
                    runall_results["errors"].append(
                        {
                            "scenarioName": scenario_name,
                            "difficulty": difficulty,
                            "seed": args.seed,
                            "threadId": args.threadId,
                            "error": repr(e),
                        }
                    )

        # Write overall summary
        runall_summary_file = os.path.join(runall_dir, "summary.json")
        with open(runall_summary_file, "w") as f:
            json.dump(runall_results, f, indent=4, sort_keys=True)

        logger.info("=" * 60)
        logger.info(
            f"Run-all complete. {len(runall_results['runs'])} succeeded, {len(runall_results['errors'])} failed."
        )
        logger.info(f"Summary written to {runall_summary_file}")
        logger.info("=" * 60)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
