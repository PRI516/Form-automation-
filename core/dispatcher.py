"""
Application Dispatcher
----------------------
Routes applications to the correct university filler.
Now uses HybridExecutor for fast-track + LLM fallback.
"""

from typing import Dict, Any
from core.hybrid_executor import HybridExecutor, ExecutionResult


async def dispatch_application(university: str, data: dict) -> dict:
    """
    Dispatch an application to the appropriate university filler.
    Uses hybrid execution (fast-track first, LLM fallback).
    """

    # Import fillers
    filler = _get_filler(university)

    if not filler:
        return {
            "success": False,
            "error": f"No filler found for university: {university}"
        }

    # Use hybrid executor
    executor = HybridExecutor(filler)
    result: ExecutionResult = await executor.execute(data)

    # Format response
    return {
        "success": result.success,
        "summary": result.message,
        "execution_mode": result.mode.value,
        "tokens_used": result.tokens_used,
        "selector_healed": result.selector_healed,
        "fast_track_report": _report_to_dict(result.fast_track_report) if result.fast_track_report else None,
    }


def _get_filler(university: str):
    """Get the filler instance for a university."""

    # Import all fillers
    try:
        if university == "greenwich":
            from universities.greenwich.filler import GreenwichFiller
            return GreenwichFiller()

        elif university == "ntu":
            from universities.ntu.filler import NTUFiller
            return NTUFiller()

        elif university == "londonmet":
            from universities.londonmet.filler import LondonMetFiller
            return LondonMetFiller()

        elif university == "wtsd":
            from universities.wtsd.filler import WTSDFiller
            return WTSDFiller()

        elif university == "dublin":
            from universities.dublin.filler import DublinFiller
            return DublinFiller()
        
        elif university == "wtsdint":
            from universities.wtsdInternational.filler import WTSDINTFiller
            return WTSDINTFiller()
        
        # Try generic import pattern for auto-generated fillers.
        # Tries several class name conventions:
        #   - "DublinFiller"            (simple capitalize)
        #   - "DublinInternationalFiller"  (title_case of underscore name)
        #   - Any class in the module whose name ends with "Filler"
        else:
            try:
                module = __import__(
                    f"universities.{university}.filler", fromlist=["filler"])
                # Strategy 1: simple title-case (e.g. dublin → DublinFiller)
                class_name = f"{university.title()}Filler"
                filler_class = getattr(module, class_name, None)
                # Strategy 2: PascalCase from underscore segments (dublin_intl → DublinIntlFiller)
                if not filler_class:
                    pascal = "".join(w.title()
                                     for w in university.split("_")) + "Filler"
                    filler_class = getattr(module, pascal, None)
                # Strategy 3: scan for any class ending in Filler
                if not filler_class:
                    import inspect
                    for name, obj in inspect.getmembers(module, inspect.isclass):
                        if name.endswith("Filler") and name != "BaseUniversityFiller":
                            filler_class = obj
                            break
                if filler_class:
                    return filler_class()
            except ImportError:
                pass

        return None

    except Exception as e:
        print(f"[Dispatcher] Error loading filler for {university}: {e}")
        return None


def _report_to_dict(report) -> dict:
    """Convert FastTrackReport to dict."""
    if not report:
        return None
    return {
        "result": report.result.value,
        "message": report.message,
        "fields_filled": report.fields_filled,
        "fields_failed": report.fields_failed,
        "failed_field": report.failed_field,
        "elapsed_seconds": report.elapsed_seconds,
    }
