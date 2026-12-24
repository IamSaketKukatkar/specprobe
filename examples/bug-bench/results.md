| Planted bug | Caught by | Seeds that found it | Requests sent in the run until first seen (min / median / max) | Case number within its own operation (median / max) |
|---|---|---|---|---|
| `limit-off-by-one`: GET /items accepts limit=51 although the maximum is 50 (wrote > 51 instead of > 50) | `invalid-accepted` on `GET /items` | 20/20 | 19 / 20 / 20 | 15 / 15 |
| `unicode-500`: POST /items crashes when the name has a non-ASCII character | `server-error` on `POST /items` | 20/20 | 80 / 87 / 95 | 4 / 4 |
| `missing-field`: the item serializer drops fields whose value is 0, so price or quantity can vanish | `response-schema` on `POST /items` | 20/20 | 95 / 101.5 / 109 | 18 / 18 |
| `wrong-status`: DELETE /items/{itemId} answers 200 with a body instead of the documented 204 | `undocumented-status` on `DELETE /items/{itemId}` | 20/20 | 379 / 387.5 / 394 | 2 / 2 |
| `negative-quantity`: POST /orders forgets the lower bound and accepts quantity 0 or below | `invalid-accepted` on `POST /orders` | 20/20 | 561 / 568 / 580 | 86 / 93 |
| `leak-field`: item responses include an undocumented internal_cost field | `response-schema` on `GET /items` | 20/20 | 4 / 4 / 4 | 1 / 1 |
| `empty-array-crash`: POST /stats divides by zero when values is an empty array | `server-error` on `POST /stats` | 20/20 | 679 / 687 / 695 | 2 / 2 |
| `html-404`: an unknown item id answers 404 as text/html instead of the documented JSON error | `content-type` on `GET /items/{itemId}` | 20/20 | 178 / 185 / 197 | 1 / 4 |
| `null-crash`: POST /items crashes when the optional description is null (allowed by the schema) | `server-error` on `POST /items` | 20/20 | 84 / 144.5 / 161 | 59 / 70 |
| `use-after-delete`: DELETE answers 204 but the item can still be fetched afterwards | `use-after-delete` on `GET /items/{itemId}` | 20/20 | 773 / 788 / 799 | 106 / 108 |
| `ignores-enum`: GET /search silently accepts a sort value that is not in the enum | `invalid-accepted` on `GET /search` | 20/20 | 589 / 596 / 604 | 11 / 11 |
| `rejects-max-length`: POST /items refuses a name of exactly 40 characters (the documented maximum) | `valid-rejected` on `POST /items` | 20/20 | 91 / 97.5 / 105 | 14 / 14 |
