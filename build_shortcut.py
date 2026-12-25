#!/usr/bin/env python3
"""Generate an unsigned (and optionally signed) Apple Shortcut for iOS/macOS.

The Shortcut mirrors location-inserter:
1. Checks Apple Calendar for an active flight event (for example "Flight to Seattle (FI 681)").
2. When a flight is active and an FR24 API token is configured, queries Flightradar24 live
   flight positions and formats:
     62.14°N, 48.22°W, 11278m (FL370) | FI681 KEF-SEA
3. Otherwise uses native iOS Current Location (GPS + barometer), falling back to the
   configured DSM elevation endpoint when altitude is unavailable, and formats:
     47.49°N, 121.80°W, 150.75m | North Bend, United States
4. Copies the signature block to the clipboard and shows a confirmation notification.
"""

from __future__ import annotations

import argparse
import plistlib
import subprocess
import uuid
from pathlib import Path
from typing import Any


def _uid() -> str:
    return str(uuid.uuid4()).upper()


def _text_token(parts: list[str | dict[str, Any]]) -> dict[str, Any]:
    """Build a WFTextTokenString with inline variable attachments."""
    string = ""
    attachments: dict[str, dict[str, Any]] = {}
    for part in parts:
        if isinstance(part, str):
            string += part
        else:
            pos = len(string)
            string += "\ufffc"
            attachments[f"{{{pos}, 1}}"] = part
    return {
        "Value": {
            "attachmentsByRange": attachments,
            "string": string,
        },
        "WFSerializationType": "WFTextTokenString",
    }


def _var(name: str, aggrandizements: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    v: dict[str, Any] = {"Type": "Variable", "VariableName": name}
    if aggrandizements:
        v["Aggrandizements"] = aggrandizements
    return v


def _out_var(
    action_uuid: str,
    output_name: str,
    aggrandizements: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    v: dict[str, Any] = {
        "Type": "ActionOutput",
        "OutputUUID": action_uuid,
        "OutputName": output_name,
    }
    if aggrandizements:
        v["Aggrandizements"] = aggrandizements
    return v


def _dict_key(name: str, key: str) -> dict[str, Any]:
    return _var(
        name,
        [
            {
                "Type": "WFDictionaryValueVariableAggrandizement",
                "DictionaryKey": key,
            }
        ],
    )


def _action(identifier: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "WFWorkflowActionIdentifier": identifier,
        "WFWorkflowActionParameters": params or {},
    }


def _set_var(
    name: str, value_action_uuid: str | None = None, output_name: str = ""
) -> dict[str, Any]:
    params: dict[str, Any] = {"WFVariableName": name}
    if value_action_uuid:
        params["WFInput"] = {
            "Value": _out_var(value_action_uuid, output_name),
            "WFSerializationType": "WFTextTokenAttachment",
        }
    return _action("is.workflow.actions.setvariable", params)


def _text(parts: list[str | dict[str, Any]], uid: str | None = None) -> tuple[dict[str, Any], str]:
    u = uid or _uid()
    return (
        _action(
            "is.workflow.actions.gettext",
            {
                "UUID": u,
                "WFTextActionText": _text_token(parts),
            },
        ),
        u,
    )


def _format_coord_actions(
    raw_var: str,
    pos_suffix: str,
    neg_suffix: str,
    out_var: str,
) -> list[dict[str, Any]]:
    """Format a signed coordinate variable into e.g. '47.49°N' or '121.80°W'."""
    actions: list[dict[str, Any]] = []
    grp = _uid()
    # If raw_var >= 0 -> suffix = pos_suffix else neg_suffix
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp,
                "WFControlFlowMode": 0,
                "WFCondition": 3,  # is greater than or equal to
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var(raw_var),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
                "WFNumberValue": "0",
            },
        )
    )
    t_pos, u_pos = _text([pos_suffix])
    actions.append(t_pos)
    actions.append(_set_var(f"{out_var}_hemi", u_pos, "Text"))
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp, "WFControlFlowMode": 1},
        )
    )
    t_neg, u_neg = _text([neg_suffix])
    actions.append(t_neg)
    actions.append(_set_var(f"{out_var}_hemi", u_neg, "Text"))
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp, "WFControlFlowMode": 2},
        )
    )

    # abs(raw_var) via scientific math "Absolute Value"
    u_abs = _uid()
    actions.append(
        _action(
            "is.workflow.actions.math",
            {
                "UUID": u_abs,
                "WFInput": {
                    "Value": _var(raw_var),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFMathOperation": "…",
                "WFScientificMathOperation": "abs(x)",
            },
        )
    )
    u_fmt = _uid()
    actions.append(
        _action(
            "is.workflow.actions.format.number",
            {
                "UUID": u_fmt,
                "WFNumber": {
                    "Value": _out_var(u_abs, "Calculation Result"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFNumberFormatDecimalPlaces": 2,
            },
        )
    )
    t_comb, u_comb = _text(
        [
            _out_var(u_fmt, "Formatted Number"),
            _var(f"{out_var}_hemi"),
        ]
    )
    actions.append(t_comb)
    actions.append(_set_var(out_var, u_comb, "Text"))
    return actions


def build_shortcut_dict(
    *,
    name: str,
    phone: str,
    email: str,
    elevation_url: str,
    fr24_token: str = "",
) -> dict[str, Any]:
    actions: list[dict[str, Any]] = []

    actions.append(
        _action(
            "is.workflow.actions.comment",
            {
                "WFCommentActionText": (
                    "Insert Location Signature (GPS + JAXA DSM + Flightradar24 ADS-B).\n"
                    "Edit the config values below or answer the import questions. "
                    "When a flight event is active on Calendar, live ADS-B position and FL "
                    "are used."
                )
            },
        )
    )

    # Config text items (cleanly targetable by Import Questions!)
    t_name, u_name = _text([name])
    t_phone, u_phone = _text([phone])
    t_email, u_email = _text([email])
    t_elev_url, u_elev_url = _text([elevation_url])
    t_fr24, u_fr24 = _text([fr24_token])
    actions.extend(
        [
            t_name,
            _set_var("cfg_name", u_name, "Text"),
            t_phone,
            _set_var("cfg_phone", u_phone, "Text"),
            t_email,
            _set_var("cfg_email", u_email, "Text"),
            t_elev_url,
            _set_var("cfg_elevation_url", u_elev_url, "Text"),
            t_fr24,
            _set_var("cfg_fr24_token", u_fr24, "Text"),
        ]
    )

    # Default empty location_line so we know whether in-flight ADS-B succeeded
    t_empty, u_empty = _text([""])
    actions.extend([t_empty, _set_var("location_line", u_empty, "Text")])

    # 1. Check Calendar for non-all-day events overlapping [now - 45 min, now + 45 min]
    u_now = _uid()
    actions.append(_action("is.workflow.actions.date", {"UUID": u_now}))
    u_win_start = _uid()
    actions.append(
        _action(
            "is.workflow.actions.adjustdate",
            {
                "UUID": u_win_start,
                "WFAdjustOperation": "Subtract",
                "WFDate": {
                    "Value": _out_var(u_now, "Date"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFDuration": {
                    "Value": {"Magnitude": "45", "Unit": "min"},
                    "WFSerializationType": "WFQuantityFieldValue",
                },
            },
        )
    )
    u_win_end = _uid()
    actions.append(
        _action(
            "is.workflow.actions.adjustdate",
            {
                "UUID": u_win_end,
                "WFAdjustOperation": "Add",
                "WFDate": {
                    "Value": _out_var(u_now, "Date"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFDuration": {
                    "Value": {"Magnitude": "45", "Unit": "min"},
                    "WFSerializationType": "WFQuantityFieldValue",
                },
            },
        )
    )
    u_events = _uid()
    actions.append(
        _action(
            "is.workflow.actions.filter.calendarevents",
            {
                "UUID": u_events,
                "WFContentItemFilter": {
                    "Value": {
                        "WFActionParameterFilterPrefix": 1,  # All of the following
                        "WFActionParameterFilterTemplates": [
                            {
                                "Operator": 0,  # is before
                                "Property": "Start Date",
                                "Removable": True,
                                "Values": {
                                    "Date": {
                                        "Value": _out_var(u_win_end, "Adjusted Date"),
                                        "WFSerializationType": "WFTextTokenAttachment",
                                    }
                                },
                            },
                            {
                                "Operator": 2,  # is after
                                "Property": "End Date",
                                "Removable": True,
                                "Values": {
                                    "Date": {
                                        "Value": _out_var(u_win_start, "Adjusted Date"),
                                        "WFSerializationType": "WFTextTokenAttachment",
                                    }
                                },
                            },
                            {
                                "Operator": 4,  # is false
                                "Property": "Is All Day",
                                "Removable": True,
                                "Values": {"Bool": False},
                            },
                        ],
                    },
                    "WFSerializationType": "WFContentPredicateTableTemplate",
                },
                "WFContentItemLimitEnabled": True,
                "WFContentItemLimitNumber": 15,
            },
        )
    )

    # Only check FR24 if token is non-empty
    grp_tok = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_tok,
                "WFControlFlowMode": 0,
                "WFCondition": 100,  # has any value
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var("cfg_fr24_token"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            },
        )
    )

    # Loop through today's events to find one matching "(XX 123)" or "(XX1234)"
    grp_rep = _uid()
    actions.append(
        _action(
            "is.workflow.actions.repeat.each",
            {
                "GroupingIdentifier": grp_rep,
                "WFControlFlowMode": 0,
                "WFInput": {
                    "Value": _out_var(u_events, "Calendar Events"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
            },
        )
    )
    u_match = _uid()
    actions.append(
        _action(
            "is.workflow.actions.text.match",
            {
                "UUID": u_match,
                "WFMatchTextCaseSensitive": True,
                "WFMatchTextPattern": r"\(([A-Z]{2}|[A-Z]\d|\d[A-Z])\s?(\d{1,4})\)",
                "text": _text_token([_var("Repeat Item")]),
            },
        )
    )
    grp_match = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_match,
                "WFControlFlowMode": 0,
                "WFCondition": 100,  # has any value
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _out_var(u_match, "Matches"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            },
        )
    )
    # Strip parentheses and space -> e.g. "FI681"
    u_clean = _uid()
    actions.append(
        _action(
            "is.workflow.actions.text.replace",
            {
                "UUID": u_clean,
                "WFInput": _text_token([_out_var(u_match, "Matches")]),
                "WFReplaceTextFind": r"[()\s]",
                "WFReplaceTextRegularExpression": True,
                "WFReplaceTextReplace": "",
            },
        )
    )
    actions.append(_set_var("flight_no", u_clean, "Updated Text"))

    # Query FR24 live flight positions
    u_fr24_resp = _uid()
    actions.append(
        _action(
            "is.workflow.actions.downloadurl",
            {
                "UUID": u_fr24_resp,
                "WFHTTPHeaders": {
                    "Value": {
                        "WFDictionaryFieldValueItems": [
                            {
                                "WFItemType": 0,
                                "WFKey": _text_token(["Accept"]),
                                "WFValue": _text_token(["application/json"]),
                            },
                            {
                                "WFItemType": 0,
                                "WFKey": _text_token(["Accept-Version"]),
                                "WFValue": _text_token(["v1"]),
                            },
                            {
                                "WFItemType": 0,
                                "WFKey": _text_token(["Authorization"]),
                                "WFValue": _text_token(["Bearer ", _var("cfg_fr24_token")]),
                            },
                        ]
                    },
                    "WFSerializationType": "WFDictionaryFieldValue",
                },
                "WFHTTPMethod": "GET",
                "WFURL": _text_token(
                    [
                        "https://fr24api.flightradar24.com/api/live/flight-positions/full?flights=",
                        _var("flight_no"),
                    ]
                ),
            },
        )
    )
    u_data = _uid()
    actions.append(
        _action(
            "is.workflow.actions.getvalueforkey",
            {
                "UUID": u_data,
                "WFDictionaryKey": "data",
                "WFInput": {
                    "Value": _out_var(u_fr24_resp, "Contents of URL"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
            },
        )
    )
    u_first = _uid()
    actions.append(
        _action(
            "is.workflow.actions.getitemfromlist",
            {
                "UUID": u_first,
                "WFInput": {
                    "Value": _out_var(u_data, "Dictionary Value"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFItemSpecifier": "First Item",
            },
        )
    )
    actions.append(_set_var("fr24_flight", u_first, "Item from List"))

    # Check if alt > 0 (airborne)
    u_alt_ft = _uid()
    actions.append(
        _action(
            "is.workflow.actions.getvalueforkey",
            {
                "UUID": u_alt_ft,
                "WFDictionaryKey": "alt",
                "WFInput": {
                    "Value": _var("fr24_flight"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
            },
        )
    )
    actions.append(_set_var("fr24_alt_ft", u_alt_ft, "Dictionary Value"))

    grp_air = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_air,
                "WFControlFlowMode": 0,
                "WFCondition": 2,  # is greater than
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var("fr24_alt_ft"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
                "WFNumberValue": "0",
            },
        )
    )
    # Extract lat, lon, orig_iata, dest_iata
    for key, var_name in (
        ("lat", "f_lat_raw"),
        ("lon", "f_lon_raw"),
        ("orig_iata", "f_orig"),
        ("dest_iata", "f_dest"),
    ):
        u_k = _uid()
        actions.append(
            _action(
                "is.workflow.actions.getvalueforkey",
                {
                    "UUID": u_k,
                    "WFDictionaryKey": key,
                    "WFInput": {
                        "Value": _var("fr24_flight"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            )
        )
        actions.append(_set_var(var_name, u_k, "Dictionary Value"))

    actions.extend(_format_coord_actions("f_lat_raw", "°N", "°S", "f_lat"))
    actions.extend(_format_coord_actions("f_lon_raw", "°E", "°W", "f_lon"))

    # alt_m_raw = alt_ft * 0.3048
    u_alt_m_raw = _uid()
    actions.append(
        _action(
            "is.workflow.actions.math",
            {
                "UUID": u_alt_m_raw,
                "WFInput": {
                    "Value": _var("fr24_alt_ft"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFMathOperand": 0.3048,
                "WFMathOperation": "×",
            },
        )
    )
    # Match location.py: include zero-padded FL### only at or above 10,000 ft.
    grp_fl = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_fl,
                "WFControlFlowMode": 0,
                "WFCondition": 3,  # is greater than or equal to
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var("fr24_alt_ft"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
                "WFNumberValue": "10000",
            },
        )
    )
    u_alt_m = _uid()
    actions.append(
        _action(
            "is.workflow.actions.round",
            {
                "UUID": u_alt_m,
                "WFInput": {
                    "Value": _out_var(u_alt_m_raw, "Calculation Result"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFRoundMode": "Normal",
                "WFRoundTo": "Ones Place",
            },
        )
    )
    # fl = round(alt_ft / 100), zero-padded to at least 3 digits
    u_fl_raw = _uid()
    actions.append(
        _action(
            "is.workflow.actions.math",
            {
                "UUID": u_fl_raw,
                "WFInput": {
                    "Value": _var("fr24_alt_ft"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFMathOperand": 100,
                "WFMathOperation": "÷",
            },
        )
    )
    u_fl = _uid()
    actions.append(
        _action(
            "is.workflow.actions.round",
            {
                "UUID": u_fl,
                "WFInput": {
                    "Value": _out_var(u_fl_raw, "Calculation Result"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFRoundMode": "Normal",
                "WFRoundTo": "Ones Place",
            },
        )
    )
    t_fl_pre, u_fl_pre = _text(["00", _out_var(u_fl, "Rounded Number")])
    actions.append(t_fl_pre)
    u_fl_pad = _uid()
    actions.append(
        _action(
            "is.workflow.actions.text.replace",
            {
                "UUID": u_fl_pad,
                "WFInput": _text_token([_out_var(u_fl_pre, "Text")]),
                "WFReplaceTextFind": r"^0*(\d{3,})$",
                "WFReplaceTextRegularExpression": True,
                "WFReplaceTextReplace": "$1",
            },
        )
    )
    t_alt_fl, u_alt_fl = _text(
        [
            _out_var(u_alt_m, "Rounded Number"),
            "m (FL",
            _out_var(u_fl_pad, "Updated Text"),
            ")",
        ]
    )
    actions.append(t_alt_fl)
    actions.append(_set_var("f_alt_str", u_alt_fl, "Text"))
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_fl, "WFControlFlowMode": 1},
        )
    )
    u_alt_m_2dp = _uid()
    actions.append(
        _action(
            "is.workflow.actions.format.number",
            {
                "UUID": u_alt_m_2dp,
                "WFNumber": {
                    "Value": _out_var(u_alt_m_raw, "Calculation Result"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFNumberFormatDecimalPlaces": 2,
            },
        )
    )
    t_alt_plain, u_alt_plain = _text([_out_var(u_alt_m_2dp, "Formatted Number"), "m"])
    actions.append(t_alt_plain)
    actions.append(_set_var("f_alt_str", u_alt_plain, "Text"))
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_fl, "WFControlFlowMode": 2},
        )
    )

    # Match location.py/insert_location.py: append ORIG-DEST only when both exist.
    t_label_default, u_label_default = _text([_var("flight_no")])
    actions.append(t_label_default)
    actions.append(_set_var("f_label", u_label_default, "Text"))
    grp_orig = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_orig,
                "WFControlFlowMode": 0,
                "WFCondition": 100,  # has any value
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var("f_orig"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            },
        )
    )
    grp_dest = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_dest,
                "WFControlFlowMode": 0,
                "WFCondition": 100,  # has any value
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var("f_dest"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            },
        )
    )
    t_label_route, u_label_route = _text(
        [_var("flight_no"), " ", _var("f_orig"), "-", _var("f_dest")]
    )
    actions.append(t_label_route)
    actions.append(_set_var("f_label", u_label_route, "Text"))
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_dest, "WFControlFlowMode": 2},
        )
    )
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_orig, "WFControlFlowMode": 2},
        )
    )

    t_flight_line, u_flight_line = _text(
        [
            _var("f_lat"),
            ", ",
            _var("f_lon"),
            ", ",
            _var("f_alt_str"),
            " | ",
            _var("f_label"),
        ]
    )
    actions.append(t_flight_line)
    actions.append(_set_var("location_line", u_flight_line, "Text"))

    # End airborne if, match if, repeat, token if
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_air, "WFControlFlowMode": 2},
        )
    )
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_match, "WFControlFlowMode": 2},
        )
    )
    actions.append(
        _action(
            "is.workflow.actions.repeat.each",
            {"GroupingIdentifier": grp_rep, "WFControlFlowMode": 2},
        )
    )
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_tok, "WFControlFlowMode": 2},
        )
    )

    # 2. If location_line is still empty -> Ground mode (iOS GPS + barometer, fallback to JAXA DSM)
    grp_ground = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_ground,
                "WFControlFlowMode": 0,
                "WFCondition": 101,  # does not have any value
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var("location_line"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            },
        )
    )
    u_loc = _uid()
    actions.append(_action("is.workflow.actions.getcurrentlocation", {"UUID": u_loc}))
    actions.append(_set_var("cur_loc", u_loc, "Current Location"))

    for prop, var_name in (
        ("Latitude", "g_lat_raw"),
        ("Longitude", "g_lon_raw"),
        ("Altitude", "g_alt_raw"),
        ("City", "g_city"),
        ("Country", "g_country"),
    ):
        u_p = _uid()
        actions.append(
            _action(
                "is.workflow.actions.properties.locations",
                {
                    "UUID": u_p,
                    "WFContentItemPropertyName": prop,
                    "WFInput": {
                        "Value": _var("cur_loc"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            )
        )
        actions.append(_set_var(var_name, u_p, prop))

    actions.extend(_format_coord_actions("g_lat_raw", "°N", "°S", "g_lat"))
    actions.extend(_format_coord_actions("g_lon_raw", "°E", "°W", "g_lon"))

    # If g_alt_raw has no value and cfg_elevation_url has a value, query JAXA DSM endpoint
    grp_dsm = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_dsm,
                "WFControlFlowMode": 0,
                "WFCondition": 101,  # does not have any value
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var("g_alt_raw"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            },
        )
    )
    grp_dsm_url = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_dsm_url,
                "WFControlFlowMode": 0,
                "WFCondition": 100,  # has any value
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var("cfg_elevation_url"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            },
        )
    )
    u_dsm = _uid()
    actions.append(
        _action(
            "is.workflow.actions.downloadurl",
            {
                "UUID": u_dsm,
                "WFHTTPMethod": "GET",
                "WFURL": _text_token(
                    [
                        _var("cfg_elevation_url"),
                        "?lat=",
                        _var("g_lat_raw"),
                        "&lon=",
                        _var("g_lon_raw"),
                    ]
                ),
            },
        )
    )
    u_dsm_val = _uid()
    actions.append(
        _action(
            "is.workflow.actions.getvalueforkey",
            {
                "UUID": u_dsm_val,
                "WFDictionaryKey": "elevation_msl_m",
                "WFInput": {
                    "Value": _out_var(u_dsm, "Contents of URL"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
            },
        )
    )
    actions.append(_set_var("g_alt_raw", u_dsm_val, "Dictionary Value"))
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_dsm_url, "WFControlFlowMode": 2},
        )
    )
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_dsm, "WFControlFlowMode": 2},
        )
    )

    # Format ground altitude to 2 decimals when present
    grp_alt_fmt = _uid()
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {
                "GroupingIdentifier": grp_alt_fmt,
                "WFControlFlowMode": 0,
                "WFCondition": 100,  # has any value
                "WFInput": {
                    "Type": "Variable",
                    "Variable": {
                        "Value": _var("g_alt_raw"),
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            },
        )
    )
    u_alt_fmt = _uid()
    actions.append(
        _action(
            "is.workflow.actions.format.number",
            {
                "UUID": u_alt_fmt,
                "WFNumber": {
                    "Value": _var("g_alt_raw"),
                    "WFSerializationType": "WFTextTokenAttachment",
                },
                "WFNumberFormatDecimalPlaces": 2,
            },
        )
    )
    t_g_with_alt, u_g_with_alt = _text(
        [
            _var("g_lat"),
            ", ",
            _var("g_lon"),
            ", ",
            _out_var(u_alt_fmt, "Formatted Number"),
            "m | ",
            _var("g_city"),
            ", ",
            _var("g_country"),
        ]
    )
    actions.append(t_g_with_alt)
    actions.append(_set_var("location_line", u_g_with_alt, "Text"))
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_alt_fmt, "WFControlFlowMode": 1},
        )
    )
    t_g_no_alt, u_g_no_alt = _text(
        [
            _var("g_lat"),
            ", ",
            _var("g_lon"),
            " | ",
            _var("g_city"),
            ", ",
            _var("g_country"),
        ]
    )
    actions.append(t_g_no_alt)
    actions.append(_set_var("location_line", u_g_no_alt, "Text"))
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_alt_fmt, "WFControlFlowMode": 2},
        )
    )
    actions.append(
        _action(
            "is.workflow.actions.conditional",
            {"GroupingIdentifier": grp_ground, "WFControlFlowMode": 2},
        )
    )

    # 3. Assemble final 4-line signature block, copy to clipboard, and notify
    t_sig, u_sig = _text(
        [
            "---\n",
            _var("cfg_name"),
            "\n",
            _var("location_line"),
            "\n",
            _var("cfg_phone"),
            " | ",
            _var("cfg_email"),
        ]
    )
    actions.append(t_sig)
    actions.append(
        _action(
            "is.workflow.actions.setclipboard",
            {
                "WFInput": {
                    "Value": _out_var(u_sig, "Text"),
                    "WFSerializationType": "WFTextTokenAttachment",
                }
            },
        )
    )
    actions.append(
        _action(
            "is.workflow.actions.notification",
            {
                "WFNotificationActionBody": _text_token([_var("location_line")]),
                "WFNotificationActionTitle": "Location Signature Copied",
            },
        )
    )

    # Import Questions point to action indices 1, 3, 5, 7, 9 (the 5 config Text actions)
    import_questions = [
        {
            "ActionIndex": 1,
            "Category": "Parameter",
            "DefaultValue": name,
            "ParameterKey": "WFTextActionText",
            "Text": "Your display name for the signature block",
        },
        {
            "ActionIndex": 3,
            "Category": "Parameter",
            "DefaultValue": phone,
            "ParameterKey": "WFTextActionText",
            "Text": "Your phone number",
        },
        {
            "ActionIndex": 5,
            "Category": "Parameter",
            "DefaultValue": email,
            "ParameterKey": "WFTextActionText",
            "Text": "Your email address",
        },
        {
            "ActionIndex": 7,
            "Category": "Parameter",
            "DefaultValue": elevation_url,
            "ParameterKey": "WFTextActionText",
            "Text": "DSM elevation endpoint URL (used when GPS altitude is absent)",
        },
        {
            "ActionIndex": 9,
            "Category": "Parameter",
            "DefaultValue": "",
            "ParameterKey": "WFTextActionText",
            "Text": "Flightradar24 API token (optional — enables in-flight ADS-B and Flight Level)",
        },
    ]

    return {
        "WFWorkflowActions": actions,
        "WFWorkflowClientVersion": "2612.0.4",
        "WFWorkflowHasOutputFallback": False,
        "WFWorkflowHasShortcutInputVariables": False,
        "WFWorkflowIcon": {
            "WFWorkflowIconGlyphNumber": 59803,  # location pin
            "WFWorkflowIconStartColor": 463140863,  # blue
        },
        "WFWorkflowImportQuestions": import_questions,
        "WFWorkflowInputContentItemClasses": [],
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowTypes": ["NCWidget", "WatchKit"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build and optionally sign Insert Location.shortcut"
    )
    parser.add_argument("--name", default="Ada Lovelace")
    parser.add_argument("--phone", default="+1 (555) 555 5555")
    parser.add_argument("--email", default="ada@example.com")
    parser.add_argument("--elevation-url", default="https://elevation.example.com/world/elevation")
    parser.add_argument("--output", required=True, help="Output .shortcut path")
    parser.add_argument("--sign", action="store_true", help="Sign with macOS /usr/bin/shortcuts")
    args = parser.parse_args()

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shortcut = build_shortcut_dict(
        name=args.name,
        phone=args.phone,
        email=args.email,
        elevation_url=args.elevation_url,
    )

    if args.sign:
        unsigned = out_path.with_suffix(".unsigned.shortcut")
        with unsigned.open("wb") as f:
            plistlib.dump(shortcut, f, fmt=plistlib.FMT_BINARY)
        subprocess.run(
            [
                "/usr/bin/shortcuts",
                "sign",
                "--mode",
                "anyone",
                "--input",
                str(unsigned),
                "--output",
                str(out_path),
            ],
            check=True,
        )
        unsigned.unlink(missing_ok=True)
    else:
        with out_path.open("wb") as f:
            plistlib.dump(shortcut, f, fmt=plistlib.FMT_BINARY)

    print(f"Wrote {out_path} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
