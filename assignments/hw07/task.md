The lecturer's slide "How do we plan the DTO classes correctly?" (translated from Hebrew):

1. Clear purpose: DTOs present the data passed between layers or components of the system. Each DTO is kept for one specific purpose or use.
2. Minimalist: include only the fields the specific operation needs, to avoid passing unneeded data and to improve performance.
3. Validation: add validation on or inside the DTOs, to make sure the data is valid before it moves to the next layer. This can include checks of data types, ranges, Regex and so on.
4. Convertible: DTOs often have to be serialized and deserialized when they move between layers or systems. Make sure they convert easily to formats such as JSON and XML.
5. No business logic: DTOs do not hold business logic. They are meant to carry data and are not meant to perform complex operations.
6. Security: do not pass sensitive data that is not needed in DTOs.

The task, as the lecturer's representative confirmed (2026-12-02/03):
- Introduce DTOs between the layers, for all the entities (users, products, orders, categories, order items and so on).
- A DTO may be a `record`.
- AutoMapper was taught and is required for the mapping between entities and DTOs.
- Validation attributes on the DTOs are recommended: a student without them gets a comment, not a failure.
- Separate request and response DTOs, or one DTO per entity, are both accepted for now.

The lecturer's answer (2026-12-07), on where the mapping takes place:
- The mapping between entities and DTOs is done in the controller, so the service returns an entity, not a DTO.
- Students who did it differently (the service returns a DTO) must not be told about it.
