# Schedule A: Trust Assets

## What Is Schedule A?

Schedule A is a detailed inventory of all assets held by a trust. Think of it as the trust's complete property list — a snapshot of everything the trust owns at a given point in time. For trustees, Schedule A is one of the most important documents in trust administration because it establishes what you're responsible for managing.

When you take over as trustee, creating or reviewing Schedule A should be one of your very first tasks. It's the foundation for everything else you'll do: investing, distributing, accounting, and reporting.

## Where Schedule A Lives in TrustOffice

Schedule A is the page titled **Trust Assets**, reached from **Money → Trust Assets**. Members often look for a menu item called "Add Property" — there isn't one. Real estate is simply a category on this page.

Two separate controls sit on that page, and they do different jobs:

- **Add Asset** — records the asset on Schedule A: category (real estate uses **Real Property**), description, value, date acquired, ownership percentage, notes. This is the inventory entry.
- **Create Resolution** — drafts the trustee's minutes for the accompanying decision (for a new contribution, the **Accept Property into Trust** resolution). This records the decision; it does not create the Schedule A entry.

Schedule A entry and acceptance resolution answer different questions: the entry says *what the trust owns*, the resolution says *when and why the trustee accepted it*. A well-documented contribution has both. Trust Assistant can create them together in one step (`contribute_asset`) instead of making the member do two manual passes.


## What Assets Go on Schedule A

Schedule A should include every asset the trust holds. Common categories include:

### Real Estate
- Primary residences
- Vacation or rental properties
- Vacant land
- Commercial properties
- Include addresses, legal descriptions, and estimated values

### Financial Accounts
- Checking and savings accounts
- Brokerage and investment accounts
- Money market accounts
- Certificates of deposit
- Include account numbers, institutions, and balances

### Investment Holdings
- Stocks and bonds
- Mutual funds and ETFs
- Partnership interests
- Other securities
- Include number of shares, cost basis, and current values

### Retirement Accounts
- IRAs
- 401(k)s
- Other retirement assets (if payable to or held by the trust)

### Business Interests
- Ownership in LLCs, corporations, or partnerships
- Sole proprietorships
- Include percentage ownership and valuation

### Personal Property
- Vehicles (cars, boats, aircraft)
- Jewelry and valuables
- Art and collectibles
- Household furnishings
- Include descriptions and appraised values where available

### Other Assets
- Life insurance policies (if the trust is owner or beneficiary)
- Intellectual property or royalties
- Loans receivable
- Digital assets

## How to Log Assets

When creating or updating Schedule A, follow these principles:

1. **Be specific.** Don't write "bank account." Write "Chase Bank checking account ending in 4521, balance $23,450 as of January 15, 2026."

2. **Include valuations.** State the fair market value of each asset as of a specific date. For assets that fluctuate (like stocks), note the date of the valuation.

3. **Note the source.** Indicate how you determined each value — was it a bank statement, a professional appraisal, an online quote, or a reasonable estimate?

4. **Track cost basis.** Record the original purchase price or cost basis where available. This is critical for tax purposes when assets are later sold.

5. **Update regularly.** Schedule A is a living document. Revisit it when assets are bought, sold, or change significantly in value.

## Why Schedule A Matters

Schedule A serves several critical purposes in trust administration:

- **Accountability:** It establishes a clear baseline of what the trust owned when you took over, protecting you from claims that assets are missing.
- **Decision-making:** You can't manage what you don't know about. A complete inventory is essential for investment decisions and distribution planning.
- **Tax reporting:** Accurate asset records are necessary for filing Form 1041 and calculating gains or losses.
- **Beneficiary communication:** Beneficiaries have a right to know what the trust holds. Schedule A forms the basis of your accounting to them.
- **Transition:** If you step down as trustee, Schedule A ensures a smooth handoff to your successor.

## Common Pitfalls

- **Missing assets:** Forgetting to include a small account, a personal item, or a digital asset can create gaps in your records.
- **Stale valuations:** Using outdated values misrepresents the trust's financial position.
- **Vague descriptions:** "Some stocks" or "a car" don't hold up in an accounting or audit.
- **No cost basis:** Without basis information, calculating capital gains at sale time becomes difficult and may result in higher taxes.
- **Infrequent updates:** Schedule A that's years out of date is unreliable and potentially misleading.

TrustOffice helps you build and maintain an accurate Schedule A, with tools for logging assets, updating valuations, and generating reports for beneficiaries and tax professionals.

## Valuing Precious Metals (gold, silver, platinum, palladium)

Trustees holding bullion, coins, or bars face a chore every review cycle: finding out what the metal is worth today, then converting it correctly.

**Trust Assistant can price it for you.** Ask things like:

- "What's my gold worth?" / "What are 12 one-ounce gold bars worth today?"
- "I have 200 ounces of silver — what's that worth?"
- "Price my platinum holdings"
- "How much would 100 grams of gold be?"

The assistant pulls a **live reference price** from a market data source and calculates the holding value. The answer always includes three things:

1. The **price per troy ounce**
2. The **source and timestamp** of that price
3. An explicit note that it is an **estimate, not an appraisal**, and that the trustee must independently verify and decide the value to record

**How quantities are counted.** Precious metals are weighed in **troy ounces**, which are heavier than ordinary (avoirdupois) ounces: 1 troy ounce = 31.1035 grams. A "one-ounce" gold coin or bar refers to a troy ounce. If you give a weight in grams or kilograms, it is converted automatically (100 grams = 3.215 troy ounces).

**Recording the value is a separate step.** Getting a price does not change your Schedule A. If you accept the estimate, you then confirm updating the asset value; that write records the new value along with the valuation date, and it appears in your audit log. Nothing is silently overwritten.

**If the price source cannot be reached,** you'll be told plainly and asked to supply a price yourself. Trust Assistant will not guess a metals price — a fabricated number would end up in minutes and in a signed legal document.

**When a member supplies their own price** (for example, a value as of a fiscal year end), that price is used and labelled as member-supplied, never blended with the live market figure.

**Other asset types.** Live pricing exists for these four metals only. For real estate, business interests, vehicles, collectibles and similar, there is no live price source — estimate those yourself and record the figure you and your advisor settle on.
