"""forecastmanager's forecast hours, as the studio offers them to a template.

A template stores its hour as the effective time ("14:00"), not as a foreign key to
forecastmanager's ForecastPeriod: the effective time is unique, and survives a period
being relabelled ("Journalière", "Morning"...), which the label would not. And no
model here refers to forecastmanager: a migration depending on it would stop a ClimWeb
without it (IS_METEOROLOGICAL=false) from migrating.
"""
from django.apps import apps


def period_labels():
    """The site's forecast periods, as forecastmanager defines them: {"06:00": label}."""
    if not apps.is_installed("forecastmanager"):
        return {}
    from forecastmanager.forecast_settings import ForecastPeriod

    return {f"{p.forecast_effective_time:%H:%M}": p.label
            for p in ForecastPeriod.objects.order_by("forecast_effective_time")}
