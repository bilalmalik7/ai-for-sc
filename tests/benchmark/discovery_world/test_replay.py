"""tests for replay helper"""

import pytest
from saged.benchmarks.discovery_world.replay import (
    _CW,
    _CCW,
    _OPPOSITE,
    _DIRECTIONS,
    convert_deprecated_action,
    normalize_action_arg,
    build_action_json,
)


class TestConvertDeprecatedAction:
    def test_passthrough_non_deprecated(self):
        action = {"action": "OPEN", "arg1": 42}
        assert convert_deprecated_action(action, "north") == action

    @pytest.mark.parametrize("facing", _DIRECTIONS)
    def test_move_forward(self, facing):
        result = convert_deprecated_action({"action": "MOVE_FORWARD"}, facing)
        assert result["action"] == "MOVE_DIRECTION"
        assert result["arg1"] == facing

    @pytest.mark.parametrize("facing", _DIRECTIONS)
    def test_move_backward(self, facing):
        result = convert_deprecated_action({"action": "MOVE_BACKWARD"}, facing)
        assert result["action"] == "MOVE_DIRECTION"
        assert result["arg1"] == _OPPOSITE[facing]

    @pytest.mark.parametrize("facing", _DIRECTIONS)
    def test_rotate_cw(self, facing):
        result = convert_deprecated_action({"action": "ROTATE_CW"}, facing)
        assert result["action"] == "ROTATE_DIRECTION"
        assert result["arg1"] == _CW[facing]

    @pytest.mark.parametrize("facing", _DIRECTIONS)
    def test_rotate_ccw(self, facing):
        result = convert_deprecated_action({"action": "ROTATE_CCW"}, facing)
        assert result["action"] == "ROTATE_DIRECTION"
        assert result["arg1"] == _CCW[facing]

    def test_does_not_mutate_original(self):
        original = {"action": "MOVE_FORWARD"}
        convert_deprecated_action(original, "north")
        assert original["action"] == "MOVE_FORWARD"


class TestNormalizeArg:
    def test_extracts_objUUID(self):
        assert normalize_action_arg({"objUUID": 42}) == 42

    def test_extracts_uuid(self):
        assert normalize_action_arg({"uuid": 99}) == 99

    def test_passthrough_scalar(self):
        assert normalize_action_arg("Kitchen") == "Kitchen"


class TestBuildActionJson:
    def test_standarize_action_name_and_args_values(self):
        result_0 = build_action_json({"actionType": "OPEN", "arg1": {"objUUID": 1234}})
        result_1 = build_action_json({"actionType": "OPEN", "arg1": {"uuid": 1234}})
        assert result_0 == {"action": "OPEN", "arg1": 1234}
        assert result_1 == {"action": "OPEN", "arg1": 1234}

    def test_handle_dialog_option_arg(self):
        # NOTE dw internal api and ui use the action in result_0 for dialog options
        # it's handled in the wrapper in all 3 ways. but here add action name CHOOSE_DIALOG_OPTION for consistency
        result_0 = build_action_json({"chosen_dialog_option_int": 2})
        result_1 = build_action_json(
            {"actionType": "CHOOSE_DIALOG_OPTION", "chosen_dialog_option_int": 2}
        )
        result_2 = build_action_json({"action": "CHOOSE_DIALOG_OPTION", "arg1": {"objUUID": 3}})
        assert result_0["action"] == "CHOOSE_DIALOG_OPTION" and result_0["arg1"] == 2
        assert result_1["action"] == "CHOOSE_DIALOG_OPTION" and result_1["arg1"] == 2
        assert result_2["action"] == "CHOOSE_DIALOG_OPTION" and result_2["arg1"] == 3
