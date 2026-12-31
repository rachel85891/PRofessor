The lecturer's exercise "Adding a Rating" (translated from Hebrew, from the Word file):

1. Create the rating table (RATING) according to the attached SQL file.
2. Use the model `Rating.cs` and add it to the Entities folder. The namespace may need updating so that it matches the rest of the entities.
3. Add `RatingBL` and `RatingDL` in the layers, with one function that receives an object of type `Rating` and inserts the data into the DB.
4. Add a Middleware object to the project. Inject `RatingBL` into it. Note: because this is a Middleware, the injection must be done into the `Invoke` function:

```csharp
public async Task Invoke(HttpContext httpContext, IRatingBL iratingbl)
```

5. In the Middleware's `Invoke` function, fill in the following data from the received Context:
   - HOST: the address of the site we are browsing now.
   - METHOD: the method that was used to reach it.
   - PATH: the URL the request was made to.
   - REFERER: the page the request came from.
   - USER_AGENT: contains the name of the browser, its version, the operating system and its language.
   - RECORD_DATE: the date the rating was recorded.
6. Call the Middleware only when the URL contains `api`. Because this is a new Branch, call `UseRouting` before the Middleware and `UseEndpoints` after it, so that the requests to the controllers are still carried out.
7. Because this is another access to the DbContext in the same request, on a new thread, we no longer use the DbContext. In the DL file, insert into the DB with the **ADO.NET** technology (as you added products and categories).

Attached files (in the lecturer's folder):

`Rating.cs`:

```csharp
namespace Entities
{
    public partial class Rating
    {
        public int RatingId { get; set; }
        public string Host { get; set; }
        public string Method { get; set; }
        public string Path { get; set; }
        public string Referer { get; set; }
        public string UserAgent { get; set; }
        public DateTime? RecordDate { get; set; }
    }
}
```

`CreateRatingTable.sql` (the table, database `MySiteDB`):

```sql
CREATE TABLE [dbo].[RATING](
    [RATING_ID] [int] IDENTITY(1,1) NOT NULL,
    [HOST] [nvarchar](50) NULL,
    [METHOD] [nchar](10) NULL,
    [PATH] [nvarchar](50) NULL,
    [REFERER] [nvarchar](100) NULL,
    [USER_AGENT] [nvarchar](max) NULL,
    [Record_Date] [datetime] NULL,
    CONSTRAINT [PK_RATING] PRIMARY KEY CLUSTERED ([RATING_ID] ASC)
)
```

`Context.cs` (the mapping of `Rating` for a DbContext, for reference only: the insert does not use it): table `RATING`; `RatingId` is `RATING_ID`; `Host` is `HOST` (50); `Method` is `METHOD` (10, fixed length); `Path` is `PATH` (50); `RecordDate` is `Record_Date` (datetime); `Referer` is `REFERER` (100); `UserAgent` is `USER_AGENT`.

`ErrorHandlingMiddleware.cs` is an example of a Middleware class from the lecturer: a constructor that takes `RequestDelegate next`, an `Invoke(HttpContext httpContext, ILogger<...> logger)` method that calls `await _next(httpContext)` inside a try block, and an extension method `UseErrorHandlingMiddleware(this IApplicationBuilder builder)` that calls `builder.UseMiddleware<ErrorHandlingMiddleware>()`. It is only an example of the Middleware form; it is not part of the exercise.

Decisions of the developer (2026-12-29), for the checking:
- A branch for the api URLs may be `app.Map("/api", ...)`, `MapWhen` or `UseWhen`; `Contains`, `StartsWith` or `StartsWithSegments` of "api" in any letter case are all fine.
- A check of the path inside the Middleware instead of a branch is accepted, with a minor comment.
- The insert may be awaited or returned; not awaiting it is only a minor comment.
- Async ADO.NET (`ExecuteNonQueryAsync`) is not required.
