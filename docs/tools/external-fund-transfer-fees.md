---
title: External Fund Transfer Fees
layout: default
parent: Tools
nav_order: 2
permalink: /tools/external-fund-transfer-fees/
---

# External Fund Transfer Fees

This section explains the procedure for passing student group fees collected by
UBC on to participating organizations, net of the GSS administration fee. The
fee calculator is at the [bottom of the page](#calculator).

---

## Procedure

Upon receipt of student group fees from UBC:

1. **Record fees** — *General Manager*
   - Calculate the administration fee with the [calculator](#calculator) and
     download the PDF fee calculation.
   - Add an expense in Zoho Expense with two attachments: (1) the PDF
     remittance record from UBC and (2) the PDF fee calculation.
   - Record the **net transfer value** under
     `2230 - Student Group Fees Payable`.
2. **Transfer fees** — *Financial Officer*
   - Review the Zoho Expense entry.
   - **Transfers over $1,000:** initiate the payment directly.
   - **Transfers of $1,000 or less:** mark the expense as reimbursable so the
     Accountant initiates the payment in Plooto.
3. **Notify student groups** — *General Manager*
   - Notify the student group of the transfer, attaching the PDF fee
     calculation.
4. **Journal entries** — *Accountant*
   - Record the entries in `2230 - Student Group Fees Payable` and
     `4800 - External Organization Fees – Administration Recovery`, as set out
     in [Recording in Zoho Books](#recording-in-zoho-books).

---

## Recording in Zoho Books

Funds held for participating organizations are a liability, not GSS revenue. Only
the total administration fee is recorded as GSS income. The Accountant records
the following journal entries:

1. **When UBC's remittance arrives in Vancity:**
   - **Debit** `1170 - Vancity Chequing (2663)` for the transfer value
   - **Credit** `2230 - Student Group Fees Payable` for the transfer value *(tag the organization so balances reconcile cleanly)*
2. **To recognize the administration fee:**
   - **Debit** `2230 - Student Group Fees Payable` for the total administration fee
   - **Credit** `4800 - External Organization Fees – Administration Recovery` for the total administration fee
3. **When the net transfer is paid out:**
   - **Debit** `2230 - Student Group Fees Payable` for the net transfer value
   - **Credit** the account for the payment method used, for the net transfer value:
     - Paid through Vancity: `1170 - Vancity Chequing (2663)`
     - Paid through Plooto: `1130 - Plooto Clearing Account`

Once all three entries are posted, the organization's `2230` balance for the
batch is $0.

If an organization draws down its balance across multiple batches in the same
fiscal year, only check the $40 annual fee on the first batch.

---

## Fee Basis

Rates follow the February 2026 baseline in
[House-Finance Policy, Appendix III, section 3](https://gss.ubc.ca/by-laws-code-policies/):

| Fee | Baseline rate |
|-----|---------------|
| Annual flat fee | $40 once per GSS fiscal year, when due |
| Batch transfer fee | $20 for each payment batch |
| Transfer processing fee | 0.33% of the batch's total transfer value |
| Multi-transfer fee | $2 for every individual payment when a batch has more than 10 payments |

Each fee component is rounded to cents before the total administration fee and
net transfer value (Transfer value minus Total administration fee) are
calculated.

Under House-Finance Policy (Appendix III and Appendix IV), the fixed dollar fees
($40, $20, and $2) adjust each June 1 using the 12-month percentage change
(April of the previous year to March of the current year) in the
[Vancouver Consumer Price Index (CPI)](https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=1810000401),
subject to a 0% floor. Leave CPI adjustment (%) at `0.00` for the February 2026
baseline, or enter the active cumulative percentage after an annual adjustment.

---

## Calculator

Calculate the administration fee and net transfer value for one payment batch,
then download the PDF record to attach in Zoho Expense (procedure step 1) and to
send to the student group (step 3).

{% include external_fee_calculator.html %}
