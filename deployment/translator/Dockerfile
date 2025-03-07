FROM python:3.10

RUN pip install libretranslate
RUN python3 -c "from libretranslate.init import check_and_install_models; check_and_install_models(load_only_lang_codes=['fr', 'el', 'sv', 'de', 'en'])"

CMD ["libretranslate", "--port", "6000", "--host", "0.0.0.0"]