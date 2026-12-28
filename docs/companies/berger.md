# Berger

## Standing requirements

- Goods: paint and putty.
- Truck: open body. 25 ton in general; also 9 ton, 18 ton and 12-14 wheeler.
- Truck size is checked on the first call: only a 9 ton (6 wheel), 18 ton (10 wheel), 25 ton (12 wheel) or 14 wheel open body goes on (a 30 ton is not taken and is passed to the field executive team).
- Truck size is also asked for every load (form, chat, and again before a call) and must be one of those.
- Truck prices are revised every 6 months (rate sheet not recorded here yet).
- If a 30 ton truck comes up in the conversation with a truck owner, update the field executive team (logs/field_executive_alerts.jsonl).
- Loading and unloading: ₹200 per ton, both. The agent says this when an owner asks.

### The brief as received (2026-12-28)

```
truck with open body paint and putty both 25 TON IN GENERAL
# 9TON 18TON AND 12 - 14 WHEEL
Berger truck prices in every 6 month
If found 30 ton truck in conversation with the truck owner then update our field executive team
200 rs per ton loading and unloading both
```

### To confirm

- ₹200 per ton for loading and unloading: who pays whom? The agent says only that it is fixed.
- A 14 wheeler carries about 26-31 t, so it is almost a 30 ton truck, which the brief wants passed to the field executive team. It is accepted as a 14 wheel because the brief says "12 - 14 wheel", but no alert is raised for it. Should a 14 wheel also alert the team?
- Truck sizes in tonnes and wheels are matched as 6 wheel = 9 ton, 10 wheel = 18 ton, 12 wheel = 25 ton, 14 wheel = about 30 ton (FR8, TruckGuru; it varies by model). Correct them if Berger counts differently.

## Second call: the terms read before the booking is confirmed

Typed as `book <number>` in the chat. The agent reads these in parts, asks "ठीक है?" after each part and a final yes at the end. Only a clear yes goes on; a no, or two answers it cannot follow, ends the call and a person calls.

1. The driver gives ₹300 to the field executive: ₹25 for the field executive and ₹275 for Rolling Radius. If the floor is damaged a flat platform is needed: 5-6 plywood at ₹250 each, bought by the driver.
2. Safety shoes (₹100) and a safety helmet (₹100) must be bought. ₹500 daala charge during unloading.
3. Original driving licence, RC and Aadhaar card, physical or DigiLocker. No photo, no photocopy. TDS certificate: a photo or a print, either is fine. The vehicle must be insured, the loan EMI paid properly (no defaulter), no document expired. No intoxication.
4. Payment: 80% and 20%. About 6 hours once inside the factory, the same for unloading. After 24 hours, ₹1200 halting from Rolling Radius.
5. The driver must be at the loading point himself; it is his responsibility and he signs. No driving and no vehicle movement during loading and unloading. A stopper must be used.
6. ₹5000 penalty if the load is not covered properly with tarpaulin. Cash for food, diesel or other expenses can be asked for.

### The second-call brief as received (2026-12-28)

```
Second call

300 rs givein by the truck driver to field executive ( rolling radius) ( 300 = 25 to field exectutive + 275 rolling radius)
flat platform is needed in case of Floor damage ( 250Rs per plyboard 5-6 plywood if damage ) purchased by the truck driver on return 200 per plywood will be return to the main owner
Need to purchase safty shoes 100rs
safty helmet 100rs
500rs daala charge during unloading

precautions
original driving licences and RC and Addhar card physical or digilocker (no photo no photocopy)
no intoxication by rolling radius field excutive
TDS certicfication photo print any can work for proof
insurence needed for that vehicle
loan emi should be proper not a defaulter
no expiration of any documents
80%-20% payment

*****
It might need 6hours when entered inside factory same for the unloading and if they take more then 24 hours then 1200 rs as haulting charge by rolling radius

driver should be present in front of loading point its his responsablity he needs to sign it

Do not drive when loading and unloading vehicle movement is not aloowed and this will be given by driver or vehicle owner
need to use stoper while loading  and unloading

penelty whiole covering the load using tirpal 5000 penelty if not done propely
if you need cash for food other expences or deseal ask for it
```

### Second call: to confirm

- Plywood: "on return 200 per plywood will be return to the main owner". Who gets the ₹200, the driver or the owner? Not said on the call until confirmed.
- Who pays the ₹500 daala charge at unloading? Read as the driver; the call says only that it is charged.
- "no intoxication by rolling radius field executive": read as no intoxication for the driver. Confirm.
- 80%-20% payment: when is each part paid? Not said on the call.
- Halting ₹1200 after 24 hours: one time, or for each day after that? The call does not say "per day".
- "vehicle movement is not allowed and this will be given by driver or vehicle owner": what is given (a signed note?) is not said on the call.
- These terms and the first call disagree for Raydean (safety gear, who loads). They are read only on Berger bookings.
- The first call says ₹200 per ton for loading and unloading. Is that the same as the ₹500 daala charge, or a different charge?

## Load requirements log

One row for each load posted for this company, written when the company was set on the load.

| Date | Load | Route | Weight | Truck | Goods | Pickup | Posted by |
|---|---|---|---|---|---|---|---|
| 2026-12-28 | L-110765d6 | Lucknow → Kanpur | 12 t | open body | paint | 28 Dec 2026 | aman |
