import pytest

from nonsul_review.grading.readable_math import readable_math


@pytest.mark.parametrize(
    ("example", "display"),
    [
        ("이익은 $20{,}000-8{,}000=12{,}000$원이다.", "이익은 20,000-8,000=12,000원이다."),
        (r"예를 들어 \(X_1^2\times 3 \leq 75\)이다.", "예를 들어 X₁²× 3 ≤ 75이다."),
        (r"$P=\frac{5}{29}$", "P=(5/29)"),
        ("  ~~~\n$x_1$\n  ~~~", "  ~~~\n$x_1$\n  ~~~"),
        (r"$1/\frac{a+b}{c-d}$", "1/((a+b)/(c-d))"),
        (r"\[\sqrt{a^2+b^2}\]", "√(a²+b²)"),
        (r"$$f(x)=\sin(x)$$", "f(x)=sin(x)"),
        (r"둘은 $5, $10이다. 다음 값은 $x_2$이다.", "둘은 $5, $10이다. 다음 값은 x₂이다."),
        (r"`$a^2$`와 $x^2$", "`$a^2$`와 x²"),
        ("~~~md\n$x_1$\n~~~\n$x_2$", "~~~md\n$x_1$\n~~~\nx₂"),
        (r"$\begin{cases}x&x>1\end{cases}$", r"$\begin{cases}x&x>1\end{cases}$"),
        (r"$x+\frac{1}$", r"$x+\frac{1}$"),
        (r"$x^{12$", r"$x^{12$"),
        ("$x+1", "$x+1"),
    ],
)
def test_feedback_math_is_readable_without_changing_unsupported_or_code(example, display):
    assert readable_math(example) == display


@pytest.mark.parametrize(
    ("formula", "display"),
    [
        (r"\frac{1}{2x}", "(1/(2x))"),
        (r"\frac{1}{2}x", "(1/2)·x"),
        (r"\sum_{k=1}^{n} k", "∑[k=1…n] k"),
        (r"\int_0^1 x^2\,dx", "∫[0, 1] x² dx"),
        (r"\lim_{n\to\infty} a_n", "lim[n→∞] a_n"),
        (r"\binom{5}{4}", "C(5, 4)"),
        (r"P(A\mid B)", "P(A | B)"),
        (r"\frac13", "(1/3)"),
        (r"\frac{a+b}{2x} y", "((a+b)/(2x))·y"),
        (r"\frac1{ab}+\frac1a\,b", "(1/(ab))+(1/a)·b"),
        (r"\frac12(x+1)", "(1/2)·(x+1)"),
        (r"\frac{d}{dx}f(x)", "(d/(dx)) f(x)"),
        (r"\frac12^3", "(1/2)³"),
        (r"\frac12\times x", "(1/2)× x"),
        (r"\sum^n_{k=1}\frac1{2k}", "∑[k=1…n] (1/(2k))"),
        (r"\sum_{i\in I} a_i", "∑[i∈ I] a_i"),
        (r"\int^1_0 \frac{1}{2}x^2\,dx", "∫[0, 1] (1/2)·x² dx"),
        (r"P(A \mid B)=\frac{\binom54}{10}", "P(A | B)=((C(5, 4))/10)"),
    ],
)
def test_fraction_scope_and_common_operators(formula, display):
    assert readable_math("$" + formula + "$") == display


@pytest.mark.parametrize(
    "formula",
    [
        r"\frac1",
        r"\binom{5}",
        r"\int_{0}^{}",
        r"\sum_{i=1}_{1} x_i",
        r"\frac1{\unknown{x}}",
        r"\limsup_{x\to\infty} x",
        r"\sqrt[3]{x}",
    ],
)
def test_unrecognized_math_span_preserved_whole(formula):
    original = r"\(" + formula + r"\)"
    assert readable_math(original) == original


@pytest.mark.parametrize(
    ("formula", "display"),
    [
        ("a_nb_n", "a_(n)b_n"),
        ("a_nx^2", "a_(n)x²"),
        ("p_nq", "p_(n)q"),
        (r"a_{n}\!b_{n}", "a_(n)b_n"),
        (r"a_n\theta", "a_(n)θ"),
        (r"a_n+b_n", "a_n+b_n"),
        (r"a_n b_n", "a_n b_n"),
        (r"\lim_{n\to\infty} a_n", "lim[n→∞] a_n"),
        (r"\frac{1}{2}ab\sin C", "(1/2)·ab·sin C"),
        (r"a\cos B+b\tan C", "a·cos B+b·tan C"),
        (r"x\log y+y\ln z", "x·log y+y·ln z"),
        (r"\sin\cos x", "sin cos x"),
        (r"\frac12\sin x", "(1/2)·sin x"),
        (r"x\frac12", "x(1/2)"),
        (r"\frac{d}{dx}\sin x", "(d/(dx)) sin x"),
        (r"a_nb_n+\unknown{X}", r"$a_nb_n+\unknown{X}$"),
    ],
)
def test_letter_subscript_and_function_token_boundaries(formula, display):
    assert readable_math("$" + formula + "$") == display
