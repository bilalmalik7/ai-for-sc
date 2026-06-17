import os
from saged.knowledge_graph.graph_store import Neo4jGraphStore

# from saged.knowledge_graph.schemas.schema_demo import *
from dotenv import load_dotenv

from saged.benchmarks.discovery_world import DWEnvAPI
from saged.knowledge_graph.kg_dw_interface import (
    ensure_schema,
    encode_observation_to_kg,
    encode_action_to_kg,
    encode_tp_locations_to_kg,
)


def main() -> None:
    # connect to kg instance
    load_dotenv(override=True)
    uri = os.getenv("NEO4J_URI", "neo4j://127.0.0.1:7687")
    user = os.getenv("NEO4J_USER", "neo4j")
    pwd = os.getenv("NEO4J_PASSWORD", "neo4j_password")
    neo4j_db = os.getenv("NEO4J_DATABASE", "neo4j")
    # kg_store = Neo4jGraphStore(uri, auth=(user, pwd), database=neo4j_db)

    # create dw env
    dw_api = DWEnvAPI(auto_teleport=True)
    dw_api.set_frame_save_directory(".\experiments\kg_test")

    # set a gate config if needed
    # with open("experiments/dw_test/example_gate_config.json", "r") as f:
    #     env_config = GateConfig.from_dict(json.load(f))
    # dw_api.set_gate_config(env_config)
    success = dw_api.load_tutorial()
    if not success:
        raise RuntimeError("Failed to load scenario into Discovery World environment.")
    print("dw scenario loaded successfully")
    if dw_api._api is None:
        raise RuntimeError("DW API not initialized properly.")

    # get some observations from env
    # dict of {<tp_location_name>: {gridX: int, gridY: int}, ...}
    tp_locations = dw_api.get_teleport_locations()

    observations = []
    feedbacks = []
    actions = [
        # {"action": "TELEPORT_TO_LOCATION", "arg1": "Kitchen"},
        # {"action": "TELEPORT_TO_LOCATION", "arg1": "Near Elder"},
        # {"action": "TELEPORT_TO_OBJECT", "arg1": 20560},  # fridge
        {"action": "ROTATE_DIRECTION", "arg1": "south"},
        {"action": "ROTATE_DIRECTION", "arg1": "east"},
        {"action": "OPEN", "arg1": 20560},  # fridge
        {"action": "OPEN", "arg1": 21044},  # fridge
        {"action": "TALK", "arg1": 28438},  # elder
        {"action": "OPEN", "arg1": 21044},  # fridge


    ]
    obs_0 = dw_api.get_observation_currAgent()
    # add some arbitrary objects to inventory
    obs_0["ui"]["inventoryObjects"].extend(
        [
            {"name": "key", "uuid": 1234, "description": "not rusty key"},
            {"name": "mushroom", "uuid": 5678, "description": "red mushroom with"},
        ]
    )
    observations.append(obs_0)
    for action in actions:
        fb = dw_api.perform_action_currAgent(action)
        dw_api.tick_environment()
        obs = dw_api.get_observation_currAgent()
        observations.append(obs)
        feedbacks.append(fb)

    obs = dw_api.get_observation_currAgent()
    print("-" * 20)
    
    for act, fs in zip(actions, feedbacks):
        print("action:", act)
        print("action feedback:", fs)
        print("-" * 20)

    # encode information insto kg
    # with Neo4jGraphStore(uri, auth=(user, pwd), database=neo4j_db) as g:
    # start from scratch
    # kg_store.clear()
    # drop all old constraints and indexes to avoid conflicts with an older one
    # kg_store._run("DROP INDEX object_uuid IF EXISTS")
    # kg_store._run("DROP INDEX agent_uuid IF EXISTS")
    # kg_store._run("DROP INDEX step_step_id IF EXISTS")
    # kg_store._run("DROP INDEX location_name IF EXISTS")

    # ensure_schema(kg_store)
    # encode_tp_locations_to_kg(kg_store, tp_locations)
    # for idx, obs in enumerate(observations):
    #     encode_observation_to_kg(kg_store, obs)
    # for idx, (action, feedback) in enumerate(zip(actions, feedbacks)):
    #     encode_action_to_kg(kg_store, action, feedback, step_idx=idx + 1)

    # print(kg_store.summary())
    # # print("Nodes:", kg_store.get_nodes())
    # # print("Rels:", kg_store.get_relationships())
    # # nodes and rel counts
    # kg_store.close()


if __name__ == "__main__":
    main()
