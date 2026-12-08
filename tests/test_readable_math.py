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
