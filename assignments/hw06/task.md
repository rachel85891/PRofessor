Add to config
Add a log message
Implement the search in the product repository

The lecturer's answers (2026-11-29):
- Putting things in the config means: the connection string goes in `appsettings`, and the password strength parameter goes there too. Some students created separate `appsettings.json` files, one for home use and one for the seminar.
- The log message: currently the code only logs that a user has logged in. It does not cover errors yet.
- The search is a product search implemented with LINQ queries, based on the parameters of the product query below.

```csharp
public async Task<(List<Product> Items, int TotalCount)> getProducts(int position, int skip, string? desc,
    int? minPrice, int? maxPrice, int?[] categoryIds)
{
    var query = _dbContext.Products.Where(product =>
        (desc == null ? (true) : (product.Description.Contains(desc)))
        && ((minPrice == null) ? (true) : (product.Price >= minPrice))
        && ((maxPrice == null) ? (true) : (product.Price <= maxPrice))
        && ((categoryIds.Length == 0) ? (true) : (categoryIds.Contains(product.CategoryId))))
        .OrderBy(product => product.Price);

    List<Product> products = await query.Skip((position - 1) * skip)
        .Take(skip).Include(product => product.Category).ToListAsync();
    var total = await query.CountAsync();
    return (products, total);
}
```
