from ..models import Platform
from .mercado_livre import MercadoLivre
from .shein import Shein
from .shopee import Shopee

CONNECTORS = {
    Platform.MERCADO_LIVRE: MercadoLivre,
    Platform.SHOPEE: Shopee,
    Platform.SHEIN: Shein,
}


def build_connector(platform, settings, client):
    return CONNECTORS[Platform(platform)](settings, client)
