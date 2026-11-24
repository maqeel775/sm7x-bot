from app.exchanges import bybit
from app.exchanges.bingx import BingX
from app.exchanges.weex import Weex

CLIENTS = {bybit.NAME: bybit, "WEEX": Weex(), "BingX": BingX()}
