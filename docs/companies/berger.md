# Berger

## Standing requirements

- Goods: paint and putty.
- Default load values: paint and putty, open body, 25 ton. If the load is the same, the user says yes and the call goes; the form starts with these and the chat offers them (the truck ton is always required).
- Truck: open body. 25 ton in general; also 9 ton, 18 ton and 12-14 wheeler.
- Truck size is checked on the first call: only a 9 ton (6 wheel), 18 ton (10 wheel), 25 ton (12 wheel), 30 ton or 14 wheel open body goes on. A 30 ton is needed sometimes, so it is taken, and the field executive team is told.
- Truck size is also asked for every load (form, chat, and again before a call) and must be one of those.
- Confirmed by Berger: 6 wheel = 9 ton, 10 wheel = 18 ton, 12 wheel = 25 ton (14 wheel = about 30 ton).
- On the first call the agent says the size the load needs and asks the owner how many ton and how many wheels his truck is; if it is right it tells him the goods and the weight, then the price.
- Truck prices are revised every 6 months (rate sheet not recorded here yet).
- If a 30 ton truck comes up in the conversation with a truck owner, update the field executive team: the load provider's chat gets a message with the owner's phone number (also logs/field_executive_alerts.jsonl).
- Only a truck named as 30 ton alerts the team; a 14 wheel is accepted as a normal Berger truck and does not (confirmed by Berger).
- Loading and unloading: ₹200 per ton, both, paid by Rolling Radius. When an owner asks, the agent says Rolling Radius pays it. No amount is said on a call: when an owner asks, the first call says our agent will call and tell it; the second call asks him to call our agent again.

### The brief as received (2026-12-28)

```
truck with open body paint and putty both 25 TON IN GENERAL
# 9TON 18TON AND 12 - 14 WHEEL
Berger truck prices in every 6 month
If found 30 ton truck in conversation with the truck owner then update our field executive team
200 rs per ton loading and unloading both
```

## Second call: the terms read before the booking is confirmed

Typed as `book <number>` in the chat. The agent reads these in parts, asks "ठीक है?" after each part and a final yes at the end. Only a clear yes goes on; a no, or two answers it cannot follow, ends the call and a person calls. It starts by saying how many terms and precautions there are and asking if the owner wants to listen before booking; if not, it goes straight to the final yes. No payment and no amount is said while the terms are read; an amount is said only if the owner asks.

1. The driver gives the field executive the munshiyana. If the floor is damaged a flat platform is needed: 5-6 plywood, bought by the driver. Our agent will tell the rest about the plywood. _If asked: The munshiyana is ₹300 (₹25 for the field executive, ₹275 for Rolling Radius). Plywood is ₹250 each, and on return ₹200 per plywood goes to the owner._
2. Safety shoes and a safety helmet must be bought. There is a daala charge during unloading. _If asked: Safety shoes ₹100, safety helmet ₹100, daala charge ₹500 during unloading._
3. Original driving licence, RC and Aadhaar card, physical or DigiLocker. No photo, no photocopy. TDS certificate: a photo or a print, either is fine. The vehicle must be insured, the loan EMI paid properly (no defaulter), no document expired. No intoxication: the driver must not carry it and must not have taken it, and the Rolling Radius field executive checks.
4. About 6 hours once inside the factory, the same for unloading. No halting charge for the first 24 hours after the vehicle is inside the plant; after that there is a halting charge from Rolling Radius. _If asked: After 24 hours, ₹1200 per day halting from Rolling Radius._
5. The driver must be at the loading point himself; it is his responsibility and he signs. No driving and no vehicle movement during loading and unloading. A stopper must be used. If the vehicle moves and the material is harmed, the damage cost is paid by the driver or the vehicle owner.
6. There is a penalty if the load is not covered properly with tarpaulin. Cash for food, diesel or other expenses can be asked for. _If asked: The tarpaulin penalty is ₹5000._

If the owner asks how the payment is made (first or second call): 80% after loading, once the loading slip is submitted, and 20% after the POD is received. The first call also says it once the truck is right.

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

- Who pays the ₹500 daala charge at unloading, and is it a separate charge from the ₹200 per ton (which Rolling Radius pays)? Read as the driver; the call says only that it is charged.

## Load requirements log

One row for each load posted for this company, written when the company was set on the load.

| Date | Load | Route | Weight | Truck | Goods | Pickup | Posted by |
|---|---|---|---|---|---|---|---|
| 2026-12-28 | L-110765d6 | Lucknow → Kanpur | 12 t | open body | paint | 28 Dec 2026 | aman |
| 2026-12-28 | L-1e9d1fb6 | Lucknow → Kanpur | 12 t | open body | general | 28 Dec 2026 | aman |
| 2026-12-28 | LX-0093 | Pune → Chennai | 25 t | open body | paint | 28 Dec 2026 | Ravi |
| 2026-12-30 | L-0545b751 | Mumbai → Delhi | 12 t | container | general | 31 Dec 2026 | Dhruv Khandal |
| 2026-12-30 | L-61efb90c | Lucknow → Delhi | 12 t | open body | general | 30 Dec 2026 | Dhruv Khandal |
| 2026-12-30 | L-c5e77a02 | Lucknow → Kanpur | 12 t | open body | general | 30 Dec 2026 | Dhruv Khandal |
| 2026-12-30 | L-d1d0f47e | Lucknow → Kanpur | 12 t | open body | general | 30 Dec 2026 | Dhruv Khandal |
