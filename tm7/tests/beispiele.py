"""Ein Tandoor-Rezept und eine passende KI-Antwort."""

import copy

TANDOOR = {
    "id": 42,
    "name": "Kürbissuppe",
    "servings": 4,
    "steps": [
        {
            "id": 7,
            "name": "",
            "order": 1,
            "instruction": "Backofen aus lassen. Kürbis braten und kochen.",
            "step_recipe": None,
            "ingredients": [
                {"order": 2, "food": {"name": "Zwiebel"}, "unit": None, "amount": 1.0, "note": ""},
                {
                    "order": 0,
                    "food": None,
                    "unit": None,
                    "amount": 0,
                    "note": "Suppe",
                    "is_header": True,
                },
                {
                    "order": 1,
                    "food": {"name": "Hokkaido"},
                    "unit": {"name": "g"},
                    "amount": 600.0,
                    "note": "in Stücken",
                },
            ],
        },
        {
            "id": 8,
            "name": "Fertigstellen",
            "order": 2,
            "instruction": "Mit Brühe pürieren, salzen.",
            "step_recipe": None,
            "ingredients": [
                {
                    "order": 0,
                    "food": {"name": "Brühe"},
                    "unit": {"name": "l"},
                    "amount": 0.5,
                    "note": None,
                },
                {
                    "order": 1,
                    "food": {"name": "Salz"},
                    "unit": None,
                    "amount": 0,
                    "no_amount": True,
                },
            ],
        },
    ],
}

_KI = {
    "arbeitszeit_min": 10,
    "gesamtzeit_min": 35,
    "hinweise": ["Beim Pürieren ist die Suppe heiß."],
    "schritte": [
        {
            "text": "🎃 Zwiebel in den Mixtopf geben und {einstellung} zerkleinern.",
            "einstellung": {"modus": "manuell", "sekunden": 5, "stufe": "5"},
            "zutaten": [{"wort": "Zwiebel", "nr": 2}],
        },
        {
            "text": "Hokkaido und Brühe zugeben, {einstellung} garen.",
            "einstellung": {
                "modus": "manuell",
                "sekunden": 1200,
                "temperatur": 100,
                "stufe": "sanft",
                "linkslauf": True,
            },
            "zutaten": [{"wort": "Hokkaido", "nr": 1}, {"wort": "Brühe", "nr": 3}],
        },
        {
            "text": "Mit Salz würzen und {einstellung} fein pürieren.",
            "einstellung": {"modus": "puerieren", "sekunden": 60, "stufe": "7.5"},
            "zutaten": [{"wort": "Salz", "nr": 4}],
        },
    ],
}


def ki_antwort() -> dict:
    return copy.deepcopy(_KI)
