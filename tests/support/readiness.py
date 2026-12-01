"""Readiness checks for tests that need only an answer."""


async def the_database_answers() -> bool:
    return True


async def the_database_does_not_answer() -> bool:
    return False
