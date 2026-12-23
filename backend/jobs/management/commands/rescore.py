"""
Re-run the screening pipeline over stored ResumeAnalysis rows.

The dashboard serves ``ResumeAnalysis.analysis`` straight from the database, so
changing the scoring logic does not change what anyone sees until the rows are
rewritten. This recomputes them in place.

    python manage.py rescore --dry-run          # show what would change
    python manage.py rescore                    # rewrite every eligible row
    python manage.py rescore --session 3        # one session only
    python manage.py rescore --id 90 --id 91    # specific rows

Rows created before ResumeAnalysis.resume_text existed have no text to score
and are reported as skipped; re-upload those files once and they become
re-scorable from then on.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from jobs.models import ResumeAnalysis
from jobs.views import analyse_resume_for_session


class Command(BaseCommand):
    help = "Recompute stored resume analyses with the current scoring pipeline."

    def add_arguments(self, parser):
        parser.add_argument("--session", type=int, help="limit to one JobSession id")
        parser.add_argument("--id", type=int, action="append", dest="ids",
                            help="limit to specific ResumeAnalysis ids (repeatable)")
        parser.add_argument("--dry-run", action="store_true",
                            help="report the new scores without writing them")

    def handle(self, *args, **options):
        rows = ResumeAnalysis.objects.select_related("session").order_by("id")
        if options["session"] is not None:
            rows = rows.filter(session_id=options["session"])
        if options["ids"]:
            rows = rows.filter(id__in=options["ids"])

        rows = list(rows)
        if not rows:
            raise CommandError("No ResumeAnalysis rows matched.")

        dry = options["dry_run"]
        self.stdout.write(
            f"{len(rows)} row(s) matched{' - dry run, nothing will be written' if dry else ''}\n"
        )

        updated = skipped = failed = 0
        for row in rows:
            label = f"id={row.id} {row.filename[:34]}"

            if not (row.resume_text or "").strip():
                self.stdout.write(self.style.WARNING(
                    f"  SKIP  {label}: no stored resume_text (predates the field) - re-upload once"
                ))
                skipped += 1
                continue

            try:
                rank_score, breakdown, analysis = analyse_resume_for_session(
                    row.session, row.resume_text
                )
            except Exception as exc:                      # noqa: BLE001 - report and continue
                self.stdout.write(self.style.ERROR(f"  FAIL  {label}: {exc}"))
                failed += 1
                continue

            delta = rank_score - row.rank_score
            arrow = "=" if abs(delta) < 0.05 else ("^" if delta > 0 else "v")
            self.stdout.write(
                f"  {'DRY ' if dry else 'OK  '}  {label}: "
                f"{row.rank_score:.1f} -> {rank_score:.1f}  ({arrow}{abs(delta):.1f})"
            )

            if not dry:
                with transaction.atomic():
                    row.rank_score = rank_score
                    row.score_breakdown = breakdown
                    row.analysis = analysis
                    row.save(update_fields=["rank_score", "score_breakdown", "analysis"])
            updated += 1

        self.stdout.write("")
        verb = "would update" if dry else "updated"
        summary = f"{verb} {updated}, skipped {skipped}, failed {failed}"
        self.stdout.write(self.style.SUCCESS(summary) if not failed
                          else self.style.WARNING(summary))
