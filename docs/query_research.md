# What people ask about government schemes (research sample, 2026-12-20)

Purpose: see how real people phrase scheme questions, to shape the intent JSON and the tool list.
Not training data, and no personal details: questions are paraphrased (pattern kept, wording ours),
with the public source page linked. Collected by web search only.

## Sources and limits

| Source | What we got | Limit |
|---|---|---|
| myScheme search / chatbot | No query logs or trending searches are public. The chatbot shows 4 fixed starters ("Tell me about DPIIT Internship Scheme", "Eligibility criteria for Pradhan Mantri Awaas Yojana", "Application process of Kisan Credit Scheme", "Schemes for students?") and limits questions to 200 characters. | Nothing on real users |
| Our scheme FAQs | 57,895 questions (40,538 unique) inside the 5,264 cleaned schemes | Written by scheme authors, all about ONE known scheme; no discovery questions |
| Quora (web search titles) | ~60 question titles, below | Old and skewed to English, educated users; titles only |
| Reddit | Blocked for our search tool; not worked around | — |

FAQ topics (rough keyword sort of the 57,895): benefit/amount 15,818 · eligibility 12,638 ·
"what is" 5,693 · how to apply 3,385 · documents 2,341 · deadlines/timing 1,733 ·
status after applying 1,382 · contact/grievance 473 · other 14,432.

## Quora sample, by our query type

| # | Paraphrased question | Our type | Note |
|---|---|---|---|
| 1 | What government schemes are there for farmers? | 7 browse | category only |
| 2 | As a student, what government benefits can I get? | 4 persona | "entitled to" = eligibility over a list |
| 3 | Which central scheme helps unemployed youth? | 4 persona | |
| 4 | Which schemes should every Indian know about? | 7 browse | no persona at all |
| 5 | What is the best government scheme ever? | 13 out of scope | opinion |
| 6 | What is Indira Awaas Yojana? | 3 by name | **old name**: now PMAY-Gramin |
| 7 | What is "Vidhva Pansion Yojana"? | 3 by name | **misspelled Hindi name** for widow pension |
| 8 | Pension schemes for a BPL widow? I want to enrol my maid. | 4 persona | **asking for someone else** |
| 9 | Eligibility for destitute widow pension in Tamil Nadu? | 2 eligibility | state given in text |
| 10 | My maid's family is poor and educating their only daughter: any scheme or NGO? | 6 persona + need | **someone else**; NGO is out of our data |
| 11 | Who is eligible for Ayushman Bharat? | 2 eligibility | |
| 12 | Can I join Atal Pension Yojana if I'm unmarried? | 2 eligibility | one specific condition |
| 13 | Who is eligible for Deen Dayal Jan Awas Yojana? | 2 eligibility | |
| 14 | Eligibility and documents for a Mudra loan? | 1 + documents | two topics in one question |
| 15 | How do I get a Mudra loan, what's needed? | 1 how to apply | |
| 16 | Does SBI give Mudra loans, what's the procedure? | 1 how to apply | names a specific bank |
| 17 | Is there stamp duty or tax when applying for a Mudra loan? | 1 other | detail likely not in scheme text |
| 18 | What information must be entered on the PM-Kisan portal? | 1 how to apply | |
| 19 | How to apply for PM Kisan Samman Nidhi? | 1 how to apply | |
| 20 | How many days after registering do I get PM-Kisan money? | 11 timing | |
| 21 | Missed a PM-Kisan instalment: can I get it later? | status | **after applying** |
| 22 | How to check my PM-Kisan status / a specific instalment? | status | **after applying** |
| 23 | My account got a small credit from PFMS/DBT: what is it? | status | **after applying** |
| 24 | How to check PMAY status: no reply a year after applying | status | **after applying + frustration** |
| 25 | Who do I complain to about irregularities in PM-Kisan? | grievance | |
| 26 | The bank won't accept my Kisan Credit Card application: what now? | grievance | |
| 27 | How do I get a government loan to start a business? | 5 need | |
| 28 | Government loan to open a saree shop? | 6 persona + need | very specific business |
| 29 | Business loan without collateral in India? | 5 need | "without mortgage" = a condition |
| 30 | How to get a bank loan under MSME? | 5 need | |
| 31 | Why did the government waive corporate debt but not farmers' loans? | 13 out of scope | political opinion |
| 32 | What happens when farm loans are waived? | 12 general | policy question |
| 33 | Schemes for SC/ST students to study abroad? | 6 persona + need | |
| 34 | SC scholarship at a specific institute (UIET, IIM, TISS)? | 13 / 12 | institute-level, not in our data |
| 35 | Scholarships given by state governments? | 7 browse | |
| 36 | Schemes for students from poor families in Tamil Nadu? | 6 persona + need | |
| 37 | Benefit schemes for senior citizens? | 4 persona | |
| 38 | Schemes for girl-child welfare? | 4 persona | |
| 39 | Is my child eligible for an OBC non-creamy-layer certificate? | 12 general | a certificate, not a scheme |
| 40 | Can I get a driving licence with a disability? | 13 out of scope | government service, not a scheme |
| 41 | Why doesn't the government give every household a fixed monthly amount? | 13 out of scope | opinion |

Sources (Quora pages found by web search, in table order):

- https://www.quora.com/What-are-the-government-scheme-for-farmers-in-India
- https://www.quora.com/As-an-Indian-student-what-government-benefits-am-I-entitled-to
- https://www.quora.com/Which-central-government-scheme-is-for-unemployed-youth
- https://www.quora.com/What-are-the-schemes-offered-by-the-Indian-government-that-every-Indian-must-know
- https://www.quora.com/What-is-the-best-ever-scheme-of-government-of-India
- https://www.quora.com/What-is-Indira-Awaas-Yojna
- https://www.quora.com/What-is-Vidhva-Pansion-Yojana
- https://www.quora.com/What-are-the-pension-schemes-for-a-widow-in-India-who-lives-below-poverty-line-I-wish-to-enroll-my-maid-in-such-scheme
- https://www.quora.com/What-is-the-eligibility-to-obtain-a-destitute-widow-pension-in-Tamil-Nadu
- https://www.quora.com/My-maid-and-her-spouse-are-illiterate-but-they-are-educating-their-only-girl-child-Is-there-a-govt-scheme-or-NGO-to-help-her
- https://www.quora.com/Who-is-eligible-for-Ayushman-Bharat-Yojana
- https://www.quora.com/Am-I-eligible-for-Atal-Pension-Yojana-if-Im-unmarried
- https://www.quora.com/Who-is-eligible-for-Deen-Dayal-Jan-Awas-Yojana
- https://www.quora.com/What-are-eligible-criteria-and-required-documents-for-Mudra-loan
- https://www.quora.com/How-do-I-get-a-Mudra-loan-What-is-required-for-this
- https://www.quora.com/Does-SBI-give-loans-under-the-Mudra-scheme-What-is-the-procedure-to-get-a-loan-under-the-Mudra-scheme
- https://www.quora.com/Is-there-any-stamp-duty-and-taxes-levied-while-applying-for-a-PM-Mudra-loan
- https://www.quora.com/What-is-the-mandatory-information-required-to-be-submitted-on-the-PM-Kisan-portal-for-the-transfer-of-benefits
- https://www.quora.com/How-do-I-apply-for-PM-Kisan-Samman-Nidhi
- https://www.quora.com/How-many-days-will-it-take-to-get-money-from-PM-Kisan-Samman-Nidhi-after-registering-online-What-is-the-procedure-through-online
- https://www.quora.com/If-a-farmer-registered-under-PM-Kisan-Yojana-does-not-get-any-installment-within-4-months-for-any-reason-can-he-get-it-later
- https://www.quora.com/How-do-I-check-the-PM-Kisan-17th-installment-status
- https://www.quora.com/What-does-it-mean-if-my-account-was-credited-with-an-amount-of-Rs-500-by-PFMS-DBT-PM-Kisan
- https://www.quora.com/How-do-I-check-my-Pradhan-Mantri-Awas-Yojaana-status-yet-I-have-not-received-any-reply-even-after-one-year-of-repayment-of-a-bank-loan
- https://www.quora.com/Who-do-I-complain-about-irregularities-in-PM-Kisan-Samman-Nidhi-Yojana
- https://www.quora.com/What-do-you-do-if-the-State-Bank-of-India-branch-doesnt-accept-your-application-for-a-PM-Kisan-credit-card
- https://www.quora.com/How-do-I-take-a-loan-for-starting-a-business-from-the-Indian-government
- https://www.quora.com/How-can-I-get-a-loan-from-the-government-to-open-my-own-textile-saree-showroom
- https://www.quora.com/How-do-I-have-a-business-loan-without-any-mortgage-in-India
- https://www.quora.com/How-can-I-get-a-loan-from-a-bank-under-MSME
- https://www.quora.com/Why-did-the-Modi-government-write-off-3-5-lakh-crores-of-corporate-debt-but-not-the-farmers-loans
- https://www.quora.com/What-are-the-consequences-of-farm-loan-waiver
- https://www.quora.com/Is-there-any-scheme-for-SC-ST-students-to-study-abroad
- https://www.quora.com/Is-there-an-SC-category-scholarship-in-the-UIET
- https://www.quora.com/What-are-the-scholarships-provided-by-the-state-government-of-India
- https://www.quora.com/What-government-programs-help-students-from-low-income-families-in-Tamil-Nadu-succeed
- https://www.quora.com/What-are-the-lists-of-beneficiary-schemes-for-senior-citizens-in-India
- https://alankaar.quora.com/Government-schemes-for-Girl-Child-Welfare
- https://www.quora.com/My-father-is-a-government-teacher-and-OC-caste-Am-I-eligible-to-get-an-OBC-NCL-certificate
- https://www.quora.com/My-right-hand-is-handicapped-but-I-can-drive-a-car-Am-I-eligible-for-DL-in-India-in-a-normal-procedure-I-heard-disabled-people-need-to-apply-for-an-invalid-carriage-but-I-do-not-need-any-adaptations-for-the-vehicle
- https://www.quora.com/Why-cant-the-Indian-government-provide-some-fixed-amount-monthly-to-every-household

## What this adds to our design

1. **"For someone else" is common** (8, 10): supports asking "Who is this for?" first.
2. **Old names, Hindi names and misspellings** (6, 7): name lookup needs aliases + fuzzy matching
   ("Indira Awaas" → PMAY-G, "Vidhva Pension" → widow pension schemes).
3. **"After applying" questions are frequent** (21–26: status, missing money, complaints) and are
   NOT in our data. Needs its own intent with a fixed answer: the official status / grievance link
   for that scheme, never a guess about someone's payment.
4. **Two topics in one question** (14): the intent must allow several topics at once.
5. **Opinion and politics** (5, 31, 41) and **non-scheme services** (39, 40): polite fixed replies.
6. **Very specific details** (16, 17, 34): bank, stamp duty, one institute. Usually not in the scheme
   text, so the answer must be "the scheme page doesn't say" plus the official link.
7. Discovery questions are short and vague (1, 3, 4, 37, 38): the bot must ask 1–3 quick questions
   rather than return hundreds of schemes.
