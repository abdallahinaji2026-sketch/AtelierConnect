from typing import Dict, List


FEEDBACK_CHOICES = {
    "Réponse utile": "helpful",
    "Fait incorrect": "incorrect_fact",
    "Information manquante": "missing_information",
    "Hors sujet ou peu claire": "irrelevant_or_unclear",
    "Autre problème": "other_issue",
}


def new_feedback_totals() -> Dict[str, int]:
    return {category: 0 for category in FEEDBACK_CHOICES.values()}


def record_assistant_feedback(
    messages: List[Dict[str, object]],
    totals: Dict[str, int],
    message_id: str,
    choice: str,
) -> bool:
    category = FEEDBACK_CHOICES.get(choice)
    if category is None:
        raise ValueError("Choisissez un avis avant de l’envoyer.")

    message = next(
        (item for item in messages if item.get("id") == message_id),
        None,
    )
    if (
        message is None
        or message.get("role") != "assistant"
        or message.get("error")
        or message.get("feedback_submitted")
    ):
        return False
    if category not in totals:
        raise ValueError("Les compteurs d’avis ne sont pas initialisés.")

    totals[category] += 1
    message["feedback_submitted"] = True
    return True
