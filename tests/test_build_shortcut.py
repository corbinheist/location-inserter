"""Tests for build_shortcut.py — structure and contract checks."""

import plistlib
import re

import pytest

import build_shortcut


def _build_default(elevation_url="https://elevation.example.com/world/elevation"):
    return build_shortcut.build_shortcut_dict(
        name="Ada Lovelace",
        phone="+1 (555) 555 5555",
        email="ada@example.com",
        elevation_url=elevation_url,
        fr24_token="",
    )


def _enclosing_conditionals(actions, target_idx):
    """Return open conditional start params enclosing actions[target_idx]."""
    stack = []
    for idx, action in enumerate(actions):
        ident = action["WFWorkflowActionIdentifier"]
        params = action["WFWorkflowActionParameters"]
        if idx == target_idx:
            return [entry for entry in stack if entry[0] == "is.workflow.actions.conditional"]
        if ident in ("is.workflow.actions.conditional", "is.workflow.actions.repeat.each"):
            mode = params.get("WFControlFlowMode")
            if mode == 0:
                stack.append((ident, params))
            elif mode == 2:
                stack.pop()
    raise AssertionError(f"target_idx {target_idx} out of range")


def _cond_var_name(params):
    return params.get("WFInput", {}).get("Variable", {}).get("Value", {}).get("VariableName")


class TestBuildShortcutDict:
    def test_serializes_to_binary_plist(self):
        shortcut = _build_default()
        raw = plistlib.dumps(shortcut, fmt=plistlib.FMT_BINARY)
        loaded = plistlib.loads(raw)
        assert loaded["WFWorkflowActions"]
        assert len(loaded["WFWorkflowImportQuestions"]) == 5

    def test_import_questions_point_to_config_text_actions(self):
        shortcut = _build_default()
        actions = shortcut["WFWorkflowActions"]
        expected = [
            "Ada Lovelace",
            "+1 (555) 555 5555",
            "ada@example.com",
            "https://elevation.example.com/world/elevation",
            "",
        ]
        questions = shortcut["WFWorkflowImportQuestions"]
        assert len(questions) == 5
        for q, exp_value in zip(questions, expected, strict=True):
            action = actions[q["ActionIndex"]]
            assert action["WFWorkflowActionIdentifier"] == "is.workflow.actions.gettext"
            text_val = action["WFWorkflowActionParameters"]["WFTextActionText"]["Value"]["string"]
            assert text_val == exp_value
            assert q["DefaultValue"] == exp_value

    def test_control_flow_blocks_are_balanced(self):
        actions = _build_default()["WFWorkflowActions"]
        stack = []
        for action in actions:
            ident = action["WFWorkflowActionIdentifier"]
            params = action["WFWorkflowActionParameters"]
            if ident in ("is.workflow.actions.conditional", "is.workflow.actions.repeat.each"):
                mode = params["WFControlFlowMode"]
                gid = params["GroupingIdentifier"]
                if mode == 0:
                    stack.append((ident, gid))
                elif mode == 1:
                    assert stack and stack[-1] == (ident, gid)
                elif mode == 2:
                    assert stack and stack[-1] == (ident, gid)
                    stack.pop()
                else:
                    pytest.fail(f"Unexpected WFControlFlowMode: {mode}")
        assert stack == []

    def test_calendar_filter_uses_active_45_minute_window(self):
        actions = _build_default()["WFWorkflowActions"]
        date_actions = [
            a for a in actions if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.date"
        ]
        assert len(date_actions) == 1
        now_uuid = date_actions[0]["WFWorkflowActionParameters"]["UUID"]

        adjust_actions = [
            a
            for a in actions
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.adjustdate"
        ]
        assert len(adjust_actions) == 2
        by_op = {
            a["WFWorkflowActionParameters"]["WFAdjustOperation"]: a["WFWorkflowActionParameters"]
            for a in adjust_actions
        }
        assert set(by_op) == {"Subtract", "Add"}
        for op_params in by_op.values():
            assert op_params["WFDate"]["Value"]["OutputUUID"] == now_uuid
            assert op_params["WFDate"]["Value"]["OutputName"] == "Date"
            dur = op_params["WFDuration"]
            assert dur["WFSerializationType"] == "WFQuantityFieldValue"
            assert dur["Value"] == {"Magnitude": "45", "Unit": "min"}

        filter_actions = [
            a
            for a in actions
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.filter.calendarevents"
        ]
        assert len(filter_actions) == 1
        tpl = filter_actions[0]["WFWorkflowActionParameters"]["WFContentItemFilter"]["Value"]
        assert tpl["WFActionParameterFilterPrefix"] == 1
        rules = tpl["WFActionParameterFilterTemplates"]
        assert all(r["Operator"] != 1002 for r in rules)

        by_prop = {r["Property"]: r for r in rules}
        assert by_prop["Start Date"]["Operator"] == 0
        assert (
            by_prop["Start Date"]["Values"]["Date"]["Value"]["OutputUUID"] == by_op["Add"]["UUID"]
        )
        assert by_prop["End Date"]["Operator"] == 2
        assert (
            by_prop["End Date"]["Values"]["Date"]["Value"]["OutputUUID"]
            == by_op["Subtract"]["UUID"]
        )
        assert by_prop["Is All Day"]["Operator"] == 4
        assert by_prop["Is All Day"]["Values"]["Bool"] is False

    def test_airborne_flight_level_threshold_and_padding(self):
        actions = _build_default()["WFWorkflowActions"]
        fl_cond_idx = next(
            i
            for i, a in enumerate(actions)
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.conditional"
            and a["WFWorkflowActionParameters"].get("WFControlFlowMode") == 0
            and _cond_var_name(a["WFWorkflowActionParameters"]) == "fr24_alt_ft"
            and a["WFWorkflowActionParameters"].get("WFCondition") == 3
        )
        fl_params = actions[fl_cond_idx]["WFWorkflowActionParameters"]
        assert fl_params["WFNumberValue"] == "10000"
        gid = fl_params["GroupingIdentifier"]

        else_idx = next(
            i
            for i, a in enumerate(actions)
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.conditional"
            and a["WFWorkflowActionParameters"].get("GroupingIdentifier") == gid
            and a["WFWorkflowActionParameters"].get("WFControlFlowMode") == 1
        )
        end_idx = next(
            i
            for i, a in enumerate(actions)
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.conditional"
            and a["WFWorkflowActionParameters"].get("GroupingIdentifier") == gid
            and a["WFWorkflowActionParameters"].get("WFControlFlowMode") == 2
        )

        # >= 10000 ft branch pads FL to 3 digits with regex replacement
        pad_actions = [
            a
            for a in actions[fl_cond_idx:else_idx]
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.text.replace"
        ]
        assert len(pad_actions) == 1
        pat = pad_actions[0]["WFWorkflowActionParameters"]["WFReplaceTextFind"]
        rep = pad_actions[0]["WFWorkflowActionParameters"]["WFReplaceTextReplace"].replace(
            "$1", r"\1"
        )
        assert (
            pad_actions[0]["WFWorkflowActionParameters"]["WFReplaceTextRegularExpression"] is True
        )
        assert re.sub(pat, rep, "005") == "005"
        assert re.sub(pat, rep, "0085") == "085"
        assert re.sub(pat, rep, "00100") == "100"
        assert re.sub(pat, rep, "00370") == "370"

        # < 10000 ft branch formats altitude to 2 decimals without FL
        else_actions = actions[else_idx:end_idx]
        fmt_actions = [
            a
            for a in else_actions
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.format.number"
        ]
        assert len(fmt_actions) == 1
        assert fmt_actions[0]["WFWorkflowActionParameters"]["WFNumberFormatDecimalPlaces"] == 2
        text_strings = [
            a["WFWorkflowActionParameters"]["WFTextActionText"]["Value"]["string"]
            for a in else_actions
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.gettext"
        ]
        assert all("FL" not in s for s in text_strings)

    def test_airborne_route_guards_orig_and_dest(self):
        actions = _build_default()["WFWorkflowActions"]
        route_text_idx = next(
            i
            for i, a in enumerate(actions)
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.gettext"
            and a["WFWorkflowActionParameters"]["WFTextActionText"]["Value"]["string"]
            == "\ufffc \ufffc-\ufffc"
        )
        enclosing = _enclosing_conditionals(actions, route_text_idx)
        guarded = [(_cond_var_name(p), p.get("WFCondition")) for _, p in enclosing]
        assert ("f_orig", 100) in guarded
        assert ("f_dest", 100) in guarded

        # Default label before guards uses flight_no only (no hyphen)
        pre_labels = [
            a
            for a in actions[:route_text_idx]
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.setvariable"
            and a["WFWorkflowActionParameters"].get("WFVariableName") == "f_label"
        ]
        assert len(pre_labels) == 1
        src_uuid = pre_labels[0]["WFWorkflowActionParameters"]["WFInput"]["Value"]["OutputUUID"]
        src_action = next(
            a for a in actions if a["WFWorkflowActionParameters"].get("UUID") == src_uuid
        )
        assert (
            src_action["WFWorkflowActionParameters"]["WFTextActionText"]["Value"]["string"]
            == "\ufffc"
        )

    def test_dsm_download_guarded_on_empty_alt_and_elevation_url(self):
        actions = _build_default()["WFWorkflowActions"]
        dsm_idx = next(
            i
            for i, a in enumerate(actions)
            if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.downloadurl"
            and "fr24api.flightradar24.com"
            not in a["WFWorkflowActionParameters"]["WFURL"]["Value"]["string"]
        )
        enclosing = _enclosing_conditionals(actions, dsm_idx)
        guarded = [(_cond_var_name(p), p.get("WFCondition")) for _, p in enclosing]
        assert ("g_alt_raw", 101) in guarded
        assert ("cfg_elevation_url", 100) in guarded
