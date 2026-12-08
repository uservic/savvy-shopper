import streamlit as st


def render_price_comparison(corridor: dict | None) -> None:
    """Отрисовывает метрики разброса цен и таблицу предложений по площадкам."""
    if not corridor or not corridor.get("offers"):
        return

    offers = corridor["offers"]
    prices = [o["price_rub"] for o in offers]
    min_p, max_p = min(prices), max(prices)

    st.subheader("📊 Сравнение предложений по площадкам")
    m1, m2, m3 = st.columns(3)
    m1.metric("Минимум рынка", f"{min_p:,} ₽".replace(",", " "))
    m2.metric("Максимум рынка", f"{max_p:,} ₽".replace(",", " "))
    m3.metric("Разница (экономия)", f"{max_p - min_p:,} ₽".replace(",", " "))

    rows = [
        {
            "Площадка": o["shop"],
            "Конфигурация": o["title"],
            "Цена (₽)": o["price_rub"],
            "Ссылка": o["url"],
        }
        for o in sorted(offers, key=lambda x: x["price_rub"])
    ]

    st.dataframe(
        rows,
        column_config={
            "Цена (₽)": st.column_config.NumberColumn(format="%d ₽"),
            "Ссылка": st.column_config.LinkColumn("Карточка товара", display_text="Открыть ↗"),
        },
        hide_index=True,
        use_container_width=True,
    )
