const METHODS = new Set([
    "GET",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
    "HEAD",
    "OPTIONS",
]);

// An operation's name with its HTTP method in that method's colour. The word stays, so colour is never the only sign.
export function MethodText({ text }: { text: string }) {
    return (
        <>
            {text.split(/(\s+)/).map((word, i) =>
                METHODS.has(word) ? (
                    <span class={`mth mth-${word.toLowerCase()}`} key={i}>
                        {word}
                    </span>
                ) : (
                    word
                ),
            )}
        </>
    );
}
