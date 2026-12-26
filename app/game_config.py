from dataclasses import dataclass
from typing import Final

BETTING_SECONDS: Final = 30
RESULT_SECONDS: Final = 5
DAILY_BONUS: Final = 50
STRATEGY_LIMIT: Final = 10
STRATEGY_BET_LIMIT: Final = 10
ROULETTE_ROWS: Final = (
    tuple(3 * column + 3 for column in range(12)),
    tuple(3 * column + 2 for column in range(12)),
    tuple(3 * column + 1 for column in range(12)),
)
RED_NUMBERS: Final = frozenset(
    {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
)
BET_GROSS_MULTIPLIERS: Final = {
    "straight": 36,
    "split": 18,
    "street": 12,
    "corner": 9,
    "six_line": 6,
    "dozen": 3,
    "column": 3,
    "red": 2,
    "black": 2,
    "even": 2,
    "odd": 2,
    "low": 2,
    "high": 2,
}

_NUMBER_POSITION = {
    number: (row, column)
    for row, values in enumerate(ROULETTE_ROWS)
    for column, number in enumerate(values)
}


@dataclass(frozen=True)
class ValidatedBet:
    bet_type: str
    selection: int | None
    amount: int


def _street(column: int) -> frozenset[int]:
    """Zwraca trzy numery ulicy dla kolumny europejskiej planszy."""
    return frozenset({3 * column + 1, 3 * column + 2, 3 * column + 3})


def _corner(row: int, column: int) -> frozenset[int]:
    """Zwraca cztery numery narożnika według faktycznego układu planszy."""
    return frozenset(
        {
            ROULETTE_ROWS[row][column],
            ROULETTE_ROWS[row][column + 1],
            ROULETTE_ROWS[row + 1][column],
            ROULETTE_ROWS[row + 1][column + 1],
        }
    )


def _six_line(column: int) -> frozenset[int]:
    """Łączy dwie sąsiednie ulice w zakład sześcioliniowy."""
    return _street(column) | _street(column + 1)


def _valid_split(first: int, second: int) -> bool:
    """Sprawdza sąsiedztwo pól, uwzględniając specjalne podziały z zerem."""
    pair = {first, second}
    if 0 in pair:
        return pair <= {0, 1, 2, 3} and len(pair) == 2
    first_row, first_column = _NUMBER_POSITION[first]
    second_row, second_column = _NUMBER_POSITION[second]
    return (
        first_row == second_row and abs(first_column - second_column) == 1
    ) or (first_column == second_column and abs(first_row - second_row) == 1)


def encode_selection(bet_type: str, selection: object) -> int | None:
    """Waliduje wybór i koduje go kompaktowo do zapisania w modelu zakładu."""
    if bet_type == "straight":
        if type(selection) is int and 0 <= selection <= 36:
            return selection
        raise ValueError("Straight selection must be one number from 0 to 36")

    if bet_type == "split":
        numbers = _number_set(selection, 2)
        first, second = sorted(numbers)
        if not _valid_split(first, second):
            raise ValueError("Split selection is not adjacent on the European board")
        return first * 37 + second

    if bet_type == "street":
        numbers = _number_set(selection, 3)
        for column in range(12):
            if numbers == _street(column):
                return column + 1
        raise ValueError("Street selection must match one board row of three")

    if bet_type == "corner":
        numbers = _number_set(selection, 4)
        for row in range(2):
            for column in range(11):
                if numbers == _corner(row, column):
                    return row * 11 + column + 1
        raise ValueError("Corner selection must match four adjacent board spaces")

    if bet_type == "six_line":
        numbers = _number_set(selection, 6)
        for column in range(11):
            if numbers == _six_line(column):
                return column + 1
        raise ValueError("Six-line selection must match two adjacent streets")

    if bet_type in {"dozen", "column"}:
        if type(selection) is int and 1 <= selection <= 3:
            return selection
        raise ValueError("Dozen and column selections must be 1, 2, or 3")

    if bet_type in {"red", "black", "even", "odd", "low", "high"}:
        if selection is None:
            return None
        raise ValueError(f"{bet_type} bets do not take a selection")

    raise ValueError("Unsupported bet type")


def _number_set(selection: object, size: int) -> frozenset[int]:
    """Wymaga dokładnej liczby unikalnych numerów europejskiej ruletki."""
    if not isinstance(selection, list) or len(selection) != size:
        raise ValueError(f"Selection must contain exactly {size} numbers")
    if any(type(number) is not int or not 0 <= number <= 36 for number in selection):
        raise ValueError("Selections must be roulette numbers from 0 to 36")
    if len(set(selection)) != size:
        raise ValueError("Selections must be unique")
    return frozenset(selection)


def decode_selection(bet_type: str, code: int | None) -> int | list[int] | None:
    """Odtwarza wybór prezentacyjny z kodu zapisanego w bazie."""
    if code is None or bet_type in {"red", "black", "even", "odd", "low", "high"}:
        return None
    if bet_type == "straight":
        return code
    if bet_type == "split":
        first, second = divmod(code, 37)
        return [first, second]
    if bet_type == "street":
        return sorted(_street(code - 1))
    if bet_type == "corner":
        row, column = divmod(code - 1, 11)
        return sorted(_corner(row, column))
    if bet_type == "six_line":
        return sorted(_six_line(code - 1))
    return code


def bet_wins(bet_type: str, code: int | None, number: int) -> bool:
    """Rozstrzyga wygraną na podstawie typu zakładu i wylosowanego pola."""
    if bet_type == "straight":
        return code == number
    if bet_type in {"split", "street", "corner", "six_line"}:
        selection = decode_selection(bet_type, code)
        return isinstance(selection, list) and number in selection
    if bet_type == "dozen":
        return number != 0 and (number - 1) // 12 + 1 == code
    if bet_type == "column":
        return number != 0 and (number - 1) % 3 + 1 == code
    if number == 0:
        return False
    if bet_type == "red":
        return number in RED_NUMBERS
    if bet_type == "black":
        return number not in RED_NUMBERS
    if bet_type == "even":
        return number % 2 == 0
    if bet_type == "odd":
        return number % 2 == 1
    if bet_type == "low":
        return 1 <= number <= 18
    if bet_type == "high":
        return 19 <= number <= 36
    return False


def gross_payout(bet_type: str, amount: int, wins: bool) -> int:
    """Zwraca wypłatę brutto, czyli wygraną razem ze zwrotem stawki."""
    return amount * BET_GROSS_MULTIPLIERS[bet_type] if wins else 0
