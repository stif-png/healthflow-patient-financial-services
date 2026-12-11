"""HealthFlow Module A: patient financial record validation.

Each check is a small function that takes ONE account record (a dict of
strings, exactly as it was read from the CSV) and returns a list of Issue
objects. An empty list means "this check found nothing wrong".
"""
