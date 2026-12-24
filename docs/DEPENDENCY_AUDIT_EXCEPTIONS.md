# Dependency audit exceptions

## Pillow — CVE-2026-137940 / GHSA-rr9w-vmjp-9cg9

- **Affected dependency:** Pillow 13.0.0, pulled in by ReportLab.
- **Status:** Upstream fix merged in Pillow PR #10641 (commit `f1d7ae17507a9131ee5f7599dd045a6ef4d40e08`), but no fixed Pillow release is available yet as of 2026-12-23.
- **Scope:** The advisory concerns explicit `PIL.ImageMath` integer division/modulo operations on mode-I images for the `INT32_MIN / -1` edge case. KitchenIQ's current PDF generation uses ReportLab paragraphs and tables; application code does not import Pillow or ImageMath.
- **Compensating control:** `backend/tests/test_dependency_security.py` scans application Python modules and fails if a Pillow import is introduced.
- **Audit handling:** CI ignores only this specific GHSA while the upstream fix is not released. All other Python advisories remain blocking.
- **Expiry/review date:** 2027-01-20. Remove this exception as soon as a fixed Pillow release is available and the dependency can be upgraded. At the review date, either upgrade to a fixed release or reassess and explicitly renew the exception with evidence.

This is a time-limited risk acceptance, not a claim that Pillow 13.0.0 is vulnerability-free.
