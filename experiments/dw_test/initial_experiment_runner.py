from saged.benchmarks import DWEnvAPI
from saged.benchmarks.discovery_world import ChunkLogger, GateConfig

from typing import Optional, Any, Callable, Tuple, Union
import os
import json
import time
from pathlib import Path

import logging

logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)

# NOTE for minimal example with costume agents / and test runs, see experiments/dw_test/examples_minimal_experiments.py


# region run agents
def run_parallel_agents(
    api: DWEnvAPI,
    sel_action_fn: Callable[..., dict[str, Any]],
    sel_action_kwargs: Optional[dict] = None,
    api_agentIdcies: Optional[list[int] | int] = None,
    num_steps: int = 10,
    stop_on_task_complete: bool = True,
    chunk_loggers: Optional[list[ChunkLogger] | ChunkLogger] = None,
):
    """Run multiple agents in parallel, action selection by defined function (sel_action_fn) and (sel_action_kwargs).
    args:
        api: DWEnwAPI instance with loaded scenario
        sel_action_fn: function that takes (agentIdx, observation, feedback) and additional kwargs as needed,
                        returns a dict representing the action to take for that agent.
        sel_action_kwargs: optional kwargs for sel_action_fn
        api_agentIdcies: list of agent indices to run in parallel (default: [0])
        num_steps: number of steps to run
        chunk_loggers: optional list of ChunkLogger instances for logging interaction data for each agent (must match length of api_agentIdcies)

        **sel_action_fn could also be an indexer for a list of predefined actions for each agent.
    returns:
        dict of agentIdx to list of action and feedback dicts for each step
    """

    if api_agentIdcies == None:
        api_agentIdcies = [0]
    if isinstance(api_agentIdcies, int):
        api_agentIdcies = [api_agentIdcies]

    if isinstance(chunk_loggers, ChunkLogger):
        chunk_loggers = [chunk_loggers]
    if chunk_loggers and len(chunk_loggers) != len(api_agentIdcies):
        print(f"Length of chunk_loggers: {len(chunk_loggers)}")
        print(f"Length of api_agentIdcies: {len(api_agentIdcies)}")
        raise ValueError("Length of chunk_loggers must match length of api_agentIdcies")

    # Record start time
    startTime = time.time()
    # initial feedback
    feedback = {}
    # task completed flag
    task_complete = False
    # for each step, select and perform action from each agent
    all_agents_actions_and_feedbacks = {agent_idx: [] for agent_idx in api_agentIdcies}
    for i in range(num_steps):
        logger.debug("\n-----------------------------------------------------------")
        logger.debug("Step " + str(i) + " of " + str(num_steps))
        logger.debug("-----------------------------------------------------------\n")
        t_i = []
        world_step_before = api.get_step_count()
        step_entries = []

        agent_completing_task = None
        # for each agent, select and perform action
        # region main loop
        for api_agentIdx in api_agentIdcies:
            t0 = time.time()
            t_i.append(t0)

            # begin environment interaction of an agent
            # get observation for agent
            observation = api.get_observation(agentIdx=api_agentIdx)
            # select action with defined function and kwargs
            # takes (agentIdx, observation, feedback, + any additional kwargs needed)
            # returns action dict
            action_json = sel_action_fn(
                agentIdx=api_agentIdx,
                observation=observation,
                feedback=feedback,
                **(sel_action_kwargs or {}),
            )
            # perform action
            feedback = api.perform_action(agentIdx=api_agentIdx, action_kwargs=action_json)
            # end environment interaction

            task_scorecard = api.get_task_scorecard()
            # create one step entry containing raw env I/O "as-is"
            step_entry = {
                "loopStep": i,
                "agentIdx": api_agentIdx,
                "worldStepBefore": world_step_before,
                "timeUnix": time.time(),
                "observation": observation,  # env output as-is
                "taskScorecard": task_scorecard,  # env output as-is
                "action": action_json,  # agent input to env
                "feedback": feedback,  # env output as-is
                "dtSelectActionSec": time.time() - t0,
            }
            step_entries.append(step_entry)

            # keep track of action - feedback pairs for all agents
            if not isinstance(action_json, dict):
                logger.warning(
                    f"Selected action is not a dict. Expected dict with action name and arguments as keys. Received: {action_json}"
                )
                all_agents_actions_and_feedbacks[api_agentIdx].append(
                    {
                        "NOT_VALID_ACTION": action_json,
                        "feedback": feedback,
                    }
                )
            else:
                action_and_feedback = action_json.copy()
                action_and_feedback["feedback"] = feedback
                all_agents_actions_and_feedbacks[api_agentIdx].append(action_and_feedback)

            task_complete = observation["ui"]["taskProgress"][0]["completed"]
            # task_complete = taskScorecard[0].get("completed", False)
            if task_complete:
                agent_completing_task = api_agentIdx
                logger.info(
                    f"Agent {agent_completing_task} completed the task at step {i}. with action:\n{json.dumps(action_json, indent=2)}, feedback:\n{json.dumps(feedback, indent=2)}"
                )
                break  # stop loop if task is complete

        t_i.append(time.time())  # last t_end of last action selection

        # tick environment after all agents have performed their action for the step
        api.tick_environment()

        # include post-tick step counter
        for j, step_entry in enumerate(step_entries):
            step_entry["dtStepSec"] = (
                t_i[j + 1] - t_i[j]
            )  # time from start to end of action sel. and exec.

            if chunk_loggers:
                chunk_loggers[j].add_entry(step_entry)

        if stop_on_task_complete and task_complete:
            task_scorcard = api.get_task_scorecard()
            task_completed_successfully = task_scorcard[0].get("completedSuccessfully", False)
            logger.info(f"Task completed at step {i}. stopping run.")
            logger.info(
                f"task completed: {task_complete}, completed successfully: {task_completed_successfully}"
            )
            break

    # get last observation and final scorecard after loop
    for api_agentIdx in api_agentIdcies:
        observation = api.get_observation(agentIdx=api_agentIdx)
        task_scorecard = api.get_task_scorecard()
        step_entry = {
            "loopStep": num_steps,
            "agentIdx": api_agentIdx,
            "worldStepBefore": api.get_step_count(),
            "timeUnix": time.time(),
            "observation": observation,
            "taskScorecard": task_scorecard,
            "action": None,
            "feedback": None,
            "worldStepAfter": api.get_step_count(),
            "dtStepSec": None,
        }
        if chunk_loggers:
            chunk_loggers[api_agentIdx].add_entry(step_entry)

    deltaTime = time.time() - startTime
    logger.debug("Elapsed time: " + str(deltaTime) + " seconds for " + str(num_steps) + " steps.")
    logger.debug("Average time per step: " + str(deltaTime / num_steps) + " seconds.")
    logger.debug("Average steps per second: " + str(num_steps / deltaTime) + " steps per second.")

    # close (and flush) loggers
    if chunk_loggers is not None:
        for chunk_logger in chunk_loggers:
            chunk_logger.close()

    return all_agents_actions_and_feedbacks


# region experiment
def run_experiment(
    api: DWEnvAPI,
    sel_action_fn: Callable[..., dict[str, Any]],
    sel_action_kwargs: Optional[dict] = None,
    num_steps: int = 10,
    stop_on_task_complete: bool = True,
    export_video: bool = False,
    dir_nameOut: str = "./outputs/dw_test",
    log_chunk_steps: int = 100,
    log_compress: bool = False,
    log_enabled: bool = True,
) -> Tuple[dict, dict[int, list[dict]]]:
    """Run a DWEnvAPI experiment with the defined action selection stratagy.
    args:
        api: DWEnwAPI instance with loaded scenario
        sel_action_fn: function that takes (agentIdx, observation, feedback) and additional kwargs as needed,
                        returns a dict representing the action to take for that agent.
        sel_action_kwargs: optional kwargs for sel_action_fn
        numSteps: number of steps to run
        export_video: whether to export video after experiment (default: False)
        dir_nameOut: output directory for logs and videos (default: "./outputs/dw_test")
        log_chunk_steps: number of steps per log chunk for ChunkLogger (default: 25)
        log_compress: whether to compress log files (default: False)
        log_enabled: whether to enable logging with ChunkLogger (default: True)

        **sel_action_fn could also be an indexer for a list of predefined actions for each agent.
    returns:
        summary: dict containing experiment results and metadata
        all_agents_actions_and_feedbacks: dict of agentIdx to list of actions and feedbacks trace
    """

    summary: dict[str, Any] = {"agents": []}
    logs_dir = Path(dir_nameOut) / "interaction_logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    num_all_gents = len(api._api.ui)
    # Only run user-controlled agents (isAgent=True), not NPCs
    api_agentIdcies = api.get_api_agents_ids()
    num_api_agents = len(api_agentIdcies)

    if not api_agentIdcies:
        raise Exception("No user-controlled agents found in the environment.")

    env_start_step = api.get_step_count()

    scenario_info = api.get_scenario_info()
    scenarioName = scenario_info.get("scenarioName", None)
    difficultyStr = scenario_info.get("difficultyStr", None)
    seed = scenario_info.get("randomSeed", None)
    if scenarioName is None or difficultyStr is None:
        raise Exception("Could not get scenario name or difficulty from API.")

    startTime = time.time()

    chunk_loggers = []
    for agentIdx in api_agentIdcies:
        chunk_logger = None
        if log_enabled:
            base_name = f"agent{agentIdx}.log"
            chunk_logger = ChunkLogger(
                out_dir=logs_dir,
                base_name=base_name,
                chunk_steps=log_chunk_steps,
                compress=log_compress,
                session_type="random_agent",
                scenarioName=scenarioName,
                difficultyStr=difficultyStr,
                seed=seed,
                taskDescription=api.get_task_scorecard()[0].get("taskDescription", ""),
                threadId=api._api.THREAD_ID,
                agentIdx=agentIdx,
                dateStarted=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
                gateConfig=api.gate_config if api.gate_config else None,
            )
            chunk_loggers.append(chunk_logger)

    startTime_run = time.time()

    # run agents in parallel
    all_agents_actions_and_feedbacks = run_parallel_agents(
        api,
        sel_action_fn=sel_action_fn,
        sel_action_kwargs=sel_action_kwargs,
        api_agentIdcies=api_agentIdcies,
        num_steps=num_steps,
        stop_on_task_complete=stop_on_task_complete,
        chunk_loggers=chunk_loggers,
    )
    deltaTime_run = time.time() - startTime_run
    deltaTime_run_agent = deltaTime_run / num_api_agents

    # num steps total
    num_env_steps = api.get_step_count()
    num_experiment_steps = num_env_steps - env_start_step
    logger.debug(
        f"Number steps total: {num_env_steps}, steps during experiment: {num_experiment_steps}."
    )
    logger.debug(
        f"Elapsed time for all {num_api_agents} agents: "
        + str(deltaTime_run)
        + " seconds for "
        + str(num_experiment_steps)
        + " steps."
    )

    # Get the final score
    finalScorecard = api.get_task_scorecard()
    logger.debug(f"Final scorecard:\n{json.dumps(finalScorecard, indent=2, sort_keys=True)}")
    # Final normalized score
    taskName = finalScorecard[0]["taskName"]

    for agentIdx in api_agentIdcies:
        logger.debug(f" # AGENT {agentIdx} #")
        finalNormalizedScore = finalScorecard[0]["scoreNormalized"]
        logger.debug(
            f"Final normalized score for task '" + taskName + "': " + str(finalNormalizedScore)
        )
        # Create a video from the random agent
        if export_video == True:
            vidName = f"agent{agentIdx}.video.mp4"
            vidFilenameOut = os.path.join(dir_nameOut, vidName)
            logger.debug("Exporting video to " + vidFilenameOut + "...")
            api.create_video_agentIdx(agentIdx=agentIdx, filenameOut=vidFilenameOut)

        stepsPerSecond = num_experiment_steps / deltaTime_run_agent
        summary["agents"].append(
            {
                "agentIdx": agentIdx,
                "isAgent": api.isUserAgent_from_idx(agentIdx),
                "isNPC": api.isNPC_from_idx(agentIdx),
                "finalNormalizedScore": finalNormalizedScore,
                "completed": finalScorecard[0]["completed"],
                "completedSuccessfully": finalScorecard[0]["completedSuccessfully"],
                "stepsPerSecond": stepsPerSecond,
                "numSteps": num_experiment_steps,
            }
        )

    summary["numApiAgents"] = num_api_agents
    summary["numTotalAgents"] = num_all_gents  # includes NPCs
    summary["envStepCountStart"] = env_start_step
    summary["envStepCountEnd"] = num_env_steps
    summary["totalEnvSteps"] = num_experiment_steps
    summary["elapsedTimeSec"] = deltaTime_run
    # summary["finalTaskScorecard"] = finalScorecard

    deltaTime = time.time() - startTime

    # print whether the task was comleted successfully and in which run
    logger.info(
        f"Task completed: {finalScorecard[0]['completed']}, completed successfully: {finalScorecard[0]['completedSuccessfully']}"
    )
    logger.info(
        f"in {num_experiment_steps} environment steps. run loop time: {deltaTime_run:.2f} seconds., total time: {deltaTime:.2f} seconds."
    )
    return summary, all_agents_actions_and_feedbacks
