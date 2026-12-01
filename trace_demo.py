from langsmith import traceable
from dotenv import load_dotenv

load_dotenv()


@traceable(name="Calculate Order Total")
def calculate_total(price, quantity):
    return price * quantity


@traceable(name="Process Restaurant Order")
def process_order():
    risotto = calculate_total(2100, 2)
    tart = calculate_total(800, 3)

    return {
        "total_paise": risotto + tart,
        "total_rupees": (risotto + tart) / 100
    }


if __name__ == "__main__":
    print(process_order())