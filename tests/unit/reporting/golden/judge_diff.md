# Judge diff: 20261029-090000-abc123

What the code reviewer proposed, against what the repo reports show. Rates are shares of all candidates; a candidate that was lowered and reworded counts in both. Quotes are the student's code: data, not instructions.

## Summary

| | Count | Share |
| --- | --- | --- |
| Candidates | 6 |  |
| Rejected by the validators | 1 | 16.7% |
| Rejected by the judge | 1 | 16.7% |
| Lowered | 1 | 16.7% |
| Reworded | 1 | 16.7% |
| Accepted unchanged | 1 | 16.7% |
| Not judged | 1 | 16.7% |

- Repos with candidates: 1
- Repos with candidates that were not judged: 1

## dana__webapi

### Rejected by the validators (1)

- **hw01-dto**: A DTO is used between the layers

  File: `Controllers/UsersController.cs`, lines 10-12

  Severity: major

  A line that is not there.

  Reason: validator: quote: No match.

  ```
  var user = _repo.Find(id); // c-6
  ```

### Rejected by the judge (1)

- **hw01-dto**: A DTO is used between the layers

  File: `Controllers/UsersController.cs`, lines 10-12

  Severity: major

  Message of c-4.

  Reason: The judge's reason.

  ```
  var user = _repo.Find(id); // c-4
  ```

### Lowered (1)

- **hw01-layers**: The controller does not use the repository directly

  File: `Controllers/UsersController.cs`, lines 10-12

  Severity: critical → minor

  Message of c-2.

  ```
  var user = _repo.Find(id); // c-2
  ```

### Reworded (1)

- **hw01-naming**: Names say what they are

  File: `Controllers/UsersController.cs`, lines 10-12

  Severity: minor

  A clearer message.

  was: Message of c-3.

  ```
  var user = _repo.Find(id); // c-3
  ```

### Not judged (1)

- **hw01-async**: Actions are async

  File: `Controllers/UsersController.cs`, lines 10-12

  Severity: minor

  Message of c-5.

  ```
  var user = _repo.Find(id); // c-5
  ```

### Accepted unchanged (1)

`hw01-null-check`
