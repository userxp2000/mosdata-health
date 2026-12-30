"""Owner normalization: map long department names to short codes.

data.mos.ru returns only long owner names, for example
"Департамент транспорта и развития дорожно-транспортной инфраструктуры города Москвы".
Reports and leaderboards need short codes such as "ДТИ".

Unmapped names resolve to ``UNKNOWN`` on purpose: collapsing every department
into its first word would silently merge unrelated agencies into one leaderboard row.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

UNKNOWN_OWNER = "UNKNOWN"

# Moscow departments by dataset volume (curated manually from data.mos.ru).
OWNER_MAPPING: dict[str, str] = {
    "Департамент транспорта и развития дорожно-транспортной инфраструктуры города Москвы": "ДТИ",
    "Департамент здравоохранения города Москвы": "ДЗМ",
    "Департамент образования и науки города Москвы": "ДОиН",
    "Департамент культурного наследия города Москвы": "ДКН",
    "Департамент градостроительной политики города Москвы": "ДГП",
    "Департамент природопользования и охраны окружающей среды города Москвы": "ДПиООС",
    "Департамент труда и социальной защиты населения города Москвы": "ДСЗН",
    "Департамент региональной безопасности и противодействия коррупции города Москвы": "ДРБ",
    "Департамент экономической политики и развития города Москвы": "ДЭПиР",
    "Московская городская дума": "МГД",
    "Правительство Москвы": "Правительство",
    "Государственная инспекция по контролю за использованием объектов недвижимости города Москвы": (
        "Мосгосэкспертиза"
    ),
    "Комитет по архитектуре и градостроительству города Москвы": "Москомархитектура",
}


def normalize_owner(long_name: str) -> str:
    """Convert a long department name into a short code.

    Args:
        long_name: Full owner name as returned by the data.mos.ru API.

    Returns:
        Short code when the name is known, otherwise ``"UNKNOWN"``.

    Examples:
        >>> normalize_owner("Департамент транспорта и развития дорожно-транспортной "
        ... "инфраструктуры города Москвы")
        'ДТИ'
        >>> normalize_owner("Какая-то новая организация")
        'UNKNOWN'
    """
    if not long_name or not long_name.strip():
        return UNKNOWN_OWNER

    code = OWNER_MAPPING.get(long_name.strip())
    if code is None:
        # Informational: unmapped names land in the leaderboard as UNKNOWN.
        # Shown only with --verbose; WARNING would spam the console on every batch.
        logger.debug("Owner is not in OWNER_MAPPING yet: %r", long_name)
        return UNKNOWN_OWNER
    return code
