# ReproAI Simulated Demo Report

> Simulated actions with real browser execution and deterministic verification. This is not live AI reproduction evidence. Paths normalized for publication.

## Summary
- **Status**: `reproduced`
- **Bug Reproduced**: `True`
- **Target URL**: `demo_site/index.html (local file URL at runtime)`
- **Steps Executed**: 5
- **Duration**: 3.087s
- **Evidence Directory**: `docs/evidence`

## Bug Report
> [SIMULATED DEMO] The cart total becomes incorrect when I apply discount coupon SAVE20 and remove an item.

## Verification & Expected vs. Actual Behavior
- **Bug Name**: `stale_discount_after_item_removal`
- **Expected**: `$64.00`
- **Actual**: `$44.00`
- **Details**: Stale SAVE20 discount detected after item removal: subtotal=$80.00, expected discount=$16.00 -> total=$64.00, displayed discount=$36.00 -> total=$44.00.

## Step-by-Step Action History
### Step 1: `click(element_id=1)`
- **Reasoning**: [Simulated] Add Wireless Headphones ($100) to cart.
- **Verification**: `bug_reproduced=False` — Cart subtotal, discount, and total are correct ($100.00).
- **Screenshots**: raw=`docs/evidence/step_01_after_raw.png`, annotated=`docs/evidence/step_01_after_annotated.png`
### Step 2: `click(element_id=2)`
- **Reasoning**: [Simulated] Add Mechanical Keyboard ($80) to cart.
- **Verification**: `bug_reproduced=False` — Cart subtotal, discount, and total are correct ($180.00).
- **Screenshots**: raw=`docs/evidence/step_02_after_raw.png`, annotated=`docs/evidence/step_02_after_annotated.png`
### Step 3: `type(element_id=10, text='SAVE20')`
- **Reasoning**: [Simulated] Enter discount coupon SAVE20.
- **Verification**: `bug_reproduced=False` — Cart subtotal, discount, and total are correct ($180.00).
- **Screenshots**: raw=`docs/evidence/step_03_after_raw.png`, annotated=`docs/evidence/step_03_after_annotated.png`
### Step 4: `click(element_id=11)`
- **Reasoning**: [Simulated] Apply coupon SAVE20.
- **Verification**: `bug_reproduced=False` — Cart subtotal, discount, and total are correct ($144.00).
- **Screenshots**: raw=`docs/evidence/step_04_after_raw.png`, annotated=`docs/evidence/step_04_after_annotated.png`
### Step 5: `click(element_id=6)`
- **Reasoning**: [Simulated] Remove Wireless Headphones to verify discount recalculation.
- **Verification**: `bug_reproduced=True` — Stale SAVE20 discount detected after item removal: subtotal=$80.00, expected discount=$16.00 -> total=$64.00, displayed discount=$36.00 -> total=$44.00.
- **Screenshots**: raw=`docs/evidence/step_05_after_raw.png`, annotated=`docs/evidence/step_05_after_annotated.png`
