from django.shortcuts import render, HttpResponse
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.apps import apps
from django.db import connection
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.clickjacking import xframe_options_exempt
from nfe_util.models import *
from mdfe_util.models import *
from lanmax.models import *
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from .reports import *
from pathlib import Path
from nfe_util.utils import *
from mdfe_util.utils import *
from datetime import datetime, time, timedelta
from io import BytesIO
import shutil, requests, os
import time as t
from .pix import *
from email_validator import validate_email, EmailNotValidError
from rest_framework.decorators import api_view
from django.db.models import Max, Sum
from django.forms.models import model_to_dict

empresas_greenmotor = [-3102, -3101, -3131, -2003, -2002, -2001, -1033, -1003, -1002, -1001, 8001, 8003, 8004, 8005, 8006, 8007]

@api_view(['GET'])
def gerar_orcamento_pdf(request, cod_pedido):
    try:
        if int(cod_pedido) < 100000000 and int(cod_pedido) > 0:
            pedido = Pedido.objects.using('greenmotor').get(cod_pedido=cod_pedido)
        else:
            pedido = Pedido.objects.using('lanmax').get(cod_pedido=cod_pedido)
    except Pedido.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Pedido não encontrado!'})
    
    cursor = connection.cursor()

    if int(pedido.cod_pedido) < 100000000 and int(pedido.cod_pedido) > 0:
        cursor.execute('EXEC GreenMotor.dbo.Pedido_Orcamento %s, %s', [pedido.cod_pedido, 0])
    else:
        cursor.execute('EXEC Lanmax.dbo.Pedido_Orcamento %s, %s', [pedido.cod_pedido, 0])

    rows = cursor.fetchall()
    rows_ordenados = sorted(rows, key=lambda x: x[4])

    keys = ('cod_pedido', 'func_comissao', 'valor_total', 'observacoes', 'valor_frete', 'nome_prod', 'descricao', 
            'quantidade', 'valor_unit_ref', 'valor_unit_prom', 'valor_item_ref', 'valor_item_prom', 'aliq_ipi',
            'nome', 'razao_social', 'cnpj', 'inscricao_estadual', 'nome_contato', 'cargo_contato', 'logradouro',
            'numero', 'bairro', 'municipio', 'estado', 'cep', 'telefone', 'telefone2', 'celular', 'email', 
            'mnemonico', 'total_icms_st', 'e_razao_social', 'e_endereco', 'e_cep', 'e_cnpj', 'e_contato', 
            'valor_unit_st', 'total_ipi', 'nacional', 'transportadora', )
    
    orcamentos = [dict(zip(keys, row)) for row in rows_ordenados]

    if int(pedido.cod_pedido) < 100000000 and int(pedido.cod_pedido) > 0:
        cursor.execute('SELECT CodPedido, Vencimento, NumParcela, Valor_, Forma, Status, DataDeposito, Obs FROM GreenMotor.dbo.Pagamentos Where CodPedido = %s ORDER BY Vencimento', [pedido.cod_pedido, ])
    else:
        cursor.execute('SELECT CodPedido, Vencimento, NumParcela, Valor_, Forma, Status, DataDeposito, Obs FROM Lanmax.dbo.Pagamentos Where CodPedido = %s ORDER BY Vencimento', [pedido.cod_pedido, ])
    
    rows = cursor.fetchall()
    keys = ('cod_pedido', 'vencimento', 'num_parcela', 'valor', 'forma', 'status', 'data_deposito', 'obs')

    pagamentos = [dict(zip(keys, row)) for row in rows]

    caminho_pdf = gerar_pdf_orcamento(request, orcamentos, pagamentos, pedido.cod_pedido)
    caminho_anexo = '\\\\192.168.10.235\\Database\\Anexos\\'

    if Path(caminho_pdf).exists():
        shutil.copy(caminho_pdf, caminho_anexo)
        return JsonResponse({'erro': False, 'mensagem': 'Orçamento PDF gerado com sucesso!'})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Ocorreu um erro ao gerar o Orçamento PDF!'})

@login_required
def consulta_status(request, cod_empresa, tipo):
    try:
        empresa = Empresa.objects.get(EmpresaFilial=cod_empresa)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'status': -1, 'mensagem': 'Empresa inexistente!'})

    try:
        if tipo.lower() == 'n':
            status = consulta_status_2g(empresa)
            titulo = f'Status SEFAZ/{empresa.emit_UF} (NF-e)'
        elif tipo.lower() == 'm':
            status = consulta_status_mdfe_2g(empresa)
            titulo = f'Status SEFAZ/{empresa.emit_UF} (MDF-e)'
        else:
            return JsonResponse({'erro': True, 'status': 0, 'titulo': 'Erro', 'mensagem': 'Tipo informado inválido!'})
        return JsonResponse({'erro': False, 'status': status[0], 'titulo': titulo, 'mensagem': status[3]})
    except:
        return JsonResponse({'erro': True, 'status': -1, 'titulo': '', 'mensagem': 'Erro!'})

@login_required
def notas_fiscais(request, cod_empresa=None):
    draw = int(request.GET.get('draw', 1))
    start = int(request.GET.get('start', 0))
    length = int(request.GET.get('length', 10))
    search_value = request.GET.get('search[value]', '')

    columns = ['Pedido', 'ide_nNF', 'status_sefaz', 'ide_serie', 'dtp', 'dest_xNome']
    order_column_index = int(request.GET.get("order[0][column]", 5))
    order_column = columns[order_column_index]
    order_dir = request.GET.get("order[0][dir]", "desc")

    if order_dir == "desc":
        order_column = f"-{order_column}"

    filtro_pedido = request.GET.get('pedido', '')
    filtro_nfe = request.GET.get('nfe', '').strip()
    filtro_status = request.GET.get('status', '').strip()

    if cod_empresa:
        try:
            empresa = Empresa.objects.get(EmpresaFilial=cod_empresa)
        except Empresa.DoesNotExist:
            return JsonResponse({'mensagem': 'Empresa inexistente!'})

        modelo_nfe = apps.get_model('nfe_util', empresa.Tabela)

        if int(cod_empresa) in empresas_greenmotor:
            pedidos = list(Pedido.objects.using('greenmotor').filter(empresa_filial=cod_empresa, cod_pedido__gte=2400000).values_list('cod_pedido', flat=True))
            queryset = modelo_nfe.objects.filter(Pedido__in=pedidos)
        else:
            pedidos = list(Pedido.objects.using('lanmax').filter(empresa_filial=cod_empresa, cod_pedido__gte=202400000).values_list('cod_pedido', flat=True))
            queryset = modelo_nfe.objects.filter(Pedido__in=pedidos)

        if filtro_pedido:
            queryset = queryset.filter(Pedido=filtro_pedido)

        if filtro_nfe:
            queryset = queryset.filter(ide_nNF__icontains=filtro_nfe)

        if filtro_status:
            queryset = queryset.filter(status_sefaz=filtro_status)

        total_filtrado = queryset.count()
        queryset = queryset.order_by(order_column)[start:start+length]

        data = [
            {
                'id_nfe': nfe.id_nfe,
                'Pedido': nfe.Pedido,
                'ide_nNF': nfe.ide_nNF.strip() if nfe.ide_nNF else '0',
                'ide_serie': nfe.ide_serie if nfe.ide_serie != 0 else 'COB',
                'status_sefaz': nfe.status_sefaz.strip() if nfe.status_sefaz else 'NFe não enviada',
                'dtp': nfe.dtp.strftime('%d/%m/%Y %H:%M:%S') if nfe.dtp else '',
                'dest_xNome': nfe.dest_xNome.strip() if nfe.dest_xNome else ''
            } for nfe in queryset
        ]

        response = {
            'draw': draw,
            'recordsTotal': modelo_nfe.objects.count(),
            'recordsFiltered': total_filtrado,
            'data': data
        }
    else:
        response = {
            'draw': draw,
            'recordsTotal': 0,
            'recorsFiltered': 0,
            'data': []
        }

    return JsonResponse(response)

@login_required
def manifestos(request, cod_empresa=None):
    draw = int(request.GET.get('draw', 1))
    start = int(request.GET.get('start', 0))
    length = int(request.GET.get('length', 10))
    search_value = request.GET.get('search[value]', '')

    columns = ['id_mdfe', 'ide_nMDF', 'status', 'ide_serie', 'data_criacao', 'UFIni', 'UFFim']
    order_column_index = int(request.GET.get("order[0][column]", 5))
    order_column = columns[order_column_index]
    order_dir = request.GET.get("order[0][dir]", "desc")

    if order_dir == "desc":
        order_column = f"-{order_column}"

    filtro_id = request.GET.get('id_mdfe', '')
    filtro_mdfe = request.GET.get('ide_nMDF', '').strip()
    filtro_status = request.GET.get('status', '').strip()

    if cod_empresa:
        try:
            empresa = Empresa.objects.get(EmpresaFilial=cod_empresa)
        except Empresa.DoesNotExist:
            return JsonResponse({'mensagem': 'Empresa inexistente!'})

        modelo_mdfe = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
        queryset = modelo_mdfe.objects.all().values_list('id_mdfe', 'ide_nMDF', 'status', 'ide_serie', 'data_criacao', 'ide_UFIni', 'ide_UFFim')

        if filtro_id:
            queryset = queryset.filter(id_mdfe=filtro_id)

        if filtro_mdfe:
            queryset = queryset.filter(ide_nMDF__icontains=filtro_mdfe)

        if filtro_status:
            queryset = queryset.filter(status=filtro_status)

        total_filtrado = queryset.count()
        queryset = queryset.order_by(order_column)[start:start+length]

        data = [
            {
                'id_mdfe': mdfe[0],
                'ide_nMDF': mdfe[1].strip() if mdfe[1] else '0',
                'ide_serie': mdfe[3] if mdfe[3] != 0 else 'COB',
                'status': mdfe[2].strip() if mdfe[2] else 'NFe não enviada',
                'data_criacao': mdfe[4].strftime('%d/%m/%Y %H:%M:%S') if mdfe[4] else '',
                'UFIni': mdfe[5],
                'UFFim': mdfe[6]
            } for mdfe in queryset
        ]

        response = {
            'draw': draw,
            'recordsTotal': modelo_mdfe.objects.count(),
            'recordsFiltered': total_filtrado,
            'data': data
        }
    else:
        response = {
            'draw': draw,
            'recordsTotal': 0,
            'recorsFiltered': 0,
            'data': []
        }

    return JsonResponse(response)

@login_required
def status_disponiveis(request, tipo, cod_empresa=None):
    if cod_empresa:
        try:
            empresa = Empresa.objects.get(EmpresaFilial=cod_empresa)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa inexistente!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

        if tipo.lower() == 'n':
            modelo_nfe = apps.get_model('nfe_util', empresa.Tabela)
            status = list(modelo_nfe.objects.all().values('status_sefaz').distinct().order_by('status_sefaz'))
        elif tipo.lower() == 'm':
            modelo_mdfe = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
            status = list(modelo_mdfe.objects.all().values('status').distinct().order_by('status'))
        else:
            return JsonResponse({'erro': True, 'mensagem': 'Tipo informado inválido!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Empresa não informada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    return JsonResponse({'erro': False, 'status_disponiveis': status}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

@login_required
def consulta_empresa(request, cod_pedido):
    if cod_pedido < 100000000:
        pedido_empresa = Pedido.objects.using('greenmotor').filter(cod_pedido=cod_pedido).values('empresa_filial').first()
    else:
        pedido_empresa = Pedido.objects.using('lanmax').filter(cod_pedido=cod_pedido).values('empresa_filial').first()

    return JsonResponse(pedido_empresa, safe=False)

# @api_view(['GET'])
@xframe_options_exempt
def gerar_danfe(request, empresa_filial, id_nfe, opcao=None):
    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
        nome_tabela_itens = apps.get_model('nfe_util', empresa.TabelaItens)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!'})

    nfe_itens = nome_tabela_itens.objects.filter(id_nfe=nfe.id_nfe).order_by('id_item')
    diretorio = Diretorio.objects.filter(CNPJ=empresa.emit_CNPJ, TipoArquivo='xmlAutorizado').first()
    xml_autorizado = Path(diretorio.Diretorio + nfe.ide_nNF + '-procNFe.xml')

    if int(nfe.ide_mod) == 65:
        return JsonResponse({'erro': True, 'mensagem': 'Pedido é cupom!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    if 'Lote' in nfe.status_sefaz or nfe.status_sefaz == 'NFe não enviada':
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não foi emitida!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    if nfe.ide_serie == 0:
        return JsonResponse({'erro': True, 'mensagem': 'Pedido é Controle Interno!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    if not nfe_itens:
        return JsonResponse({'erro': True, 'mensagem': 'Itens da Nota Fiscal não encontrada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    if not xml_autorizado.exists():
        return JsonResponse({'erro': True, 'mensagem': 'Arquivo XML Autorizado não encontrado!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    boletos = []

    if nfe.ide_idDest != 3:
        with connection.cursor() as cursor:
            if int(nfe.Pedido) <= 9999999 and int(nfe.Pedido) > 0:
                pedido = Pedido.objects.using('greenmotor').get(cod_pedido=nfe.Pedido)
                qtd_boletos = Pagamento.objects.using('greenmotor').filter(cod_pedido=nfe.Pedido, forma='BOL').count()
                qtd_nao_boletos = Pagamento.objects.using('greenmotor').filter(cod_pedido=nfe.Pedido).exclude(forma='BOL').count()
                
                if pedido.valor_total == pedido.vdnf and qtd_boletos > 0 and qtd_nao_boletos > 0:
                    cursor.execute(
                        'SELECT Vencimento, Valor_ FROM GreenMotor.dbo.Pagamentos WHERE CodPedido = %s AND Forma NOT IN(%s, %s, %s) AND (Status IS NULL OR Status <> %s) ORDER BY Vencimento',
                        [nfe.Pedido, 'PIX', 'Debito', 'DIN', 'Canc',]
                    )
                else:
                    cursor.execute(
                        "SELECT Vencimento, Valor_ FROM GreenMotor.dbo.Pagamentos WHERE CodPedido = %s AND Forma = %s AND Conta NOT LIKE %s AND CONTA NOT LIKE %s AND Status IS NULL ORDER BY Vencimento",
                        [nfe.Pedido, 'BOL', '%-Rio%', 'Ometz%']
                    )
            elif int(nfe.Pedido) > 9999999:
                pedido = Pedido.objects.using('lanmax').get(cod_pedido=nfe.Pedido)
                qtd_boletos = Pagamento.objects.using('lanmax').filter(cod_pedido=nfe.Pedido, forma='BOL').count()
                qtd_nao_boletos = Pagamento.objects.using('lanmax').filter(cod_pedido=nfe.Pedido).exclude(forma='BOL').count()

                if pedido.valor_total == pedido.vdnf and qtd_boletos > 0 and qtd_nao_boletos > 0:
                    cursor.execute(
                        'SELECT Vencimento, Valor_ FROM Lanmax.dbo.Pagamentos WHERE CodPedido = %s AND Forma NOT IN(%s, %s, %s) AND (Status IS NULL OR Status <> %s) ORDER BY Vencimento',
                        [nfe.Pedido, 'PIX', 'Debito', 'DIN', 'Canc',]
                    )
                else:
                    cursor.execute(
                        "SELECT Vencimento, Valor_ FROM Lanmax.dbo.Pagamentos WHERE CodPedido = %s AND Forma = %s AND Conta NOT LIKE %s AND CONTA NOT LIKE %s AND Status IS NULL ORDER BY Vencimento",
                        [nfe.Pedido, 'BOL', '%Rio%', 'Ometz%']
                    )

            if int(nfe.Pedido) > 0:
                rows = cursor.fetchall()
                keys = ('vencimento', 'valor')

                for row in rows:
                    boletos.append(dict(zip(keys, row)))

    pdf = gerar_pdf_danfe(empresa, nfe, nfe_itens, list(boletos))
    caminho_pdf = Path(pdf)

    if caminho_pdf.exists():
        diretorio = Diretorio.objects.filter(CNPJ=empresa.emit_CNPJ, TipoArquivo='pdfDANFe').first()
        
        # Copia para a pasta DANFE PDF da empresa correspondente
        if Path(diretorio.Diretorio).is_dir():
            # if not Path(diretorio.Diretorio + nfe.ide_nNF + '-danfe.pdf').exists():
            try:
                shutil.copy(caminho_pdf, diretorio.Diretorio)
            except Exception:
                print('Erro ao copiar a DANFE!')
                # return JsonResponse({'erro': True, 'mensagem': 'Erro ao copiar a DANFE!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
        else:
            return JsonResponse({'erro': True, 'mensagem': 'Pasta da DANFE não encontrada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

        caminho_nfe = get_path_repo(nfe, empresa)

        if not Path(caminho_nfe).is_dir():
            Path(caminho_nfe).mkdir(parents=True, exist_ok=True)

        # Copia para a pasta REPOSITORIO da empresa correspondente
        if Path(caminho_nfe).is_dir():
            # if not Path(caminho_nfe + nfe.ide_nNF + '-danfe.pdf').exists():
            try:
                shutil.copy(caminho_pdf, caminho_nfe + nfe.ide_nNF + '-danfe.pdf')
            except Exception:
                print('Erro ao copiar a DANFE!')
                # return JsonResponse({'erro': True, 'mensagem': 'Erro ao copiar a DANFE!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
        else:
            Path(caminho_nfe).mkdir(parents=True, exist_ok=True)
            return JsonResponse({'erro': True, 'mensagem': 'Pasta da NF-e não encontrada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
        
        # impressora = ''

        # win32api.ShellExecute(
        #     0,
        #     'printto',
        #     caminho_pdf,
        #     f'"{impressora}"',
        #     '.',
        #     0
        # )

        if not opcao or opcao == '0':
            caminho_pdf.unlink(missing_ok=True)
            return JsonResponse({'erro': False, 'mensagem': f'DANFE gerada com sucesso!'})
        else:
            with open(caminho_pdf, "rb") as f:
                buffer = BytesIO(f.read())

            # return JsonResponse({'erro': False, 'arquivo': nome_arquivo, 'mensagem': 'Boleto gerado com sucesso!'})
            response = HttpResponse(content_type='application/pdf')
            response['Content-Disposition'] = f'inline; filename="{caminho_pdf}"'
            response.write(buffer.getvalue())
            return response
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Erro ao gerar a DANFE!'})

    # response = HttpResponse(content_type='application/pdf')
    # response['Content-Disposition'] = f'inline; filename="danfe_{nfe.ide_nNF}.pdf"'
    # response.write(pdf)
    # return response

@xframe_options_exempt
def gerar_danfe_cce(request, empresa_filial, id_nfe, opcao=None):
    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    diretorio = Diretorio.objects.filter(CNPJ=empresa.emit_CNPJ, TipoArquivo='xmlcce').first()
    xml_cce = Path(diretorio.Diretorio + nfe.ide_nNF + '-procCCe.xml')

    if int(nfe.ide_mod) == 65:
        return JsonResponse({'erro': True, 'mensagem': 'Pedido é cupom!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    if 'Lote' in nfe.status_sefaz or nfe.status_sefaz == 'NFe não enviada':
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não foi emitida!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    if 'Carta' not in nfe.status_sefaz:
        return JsonResponse({'erro': True, 'mensagem': 'Não foi emitida CCe!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    if nfe.ide_serie == 0:
        return JsonResponse({'erro': True, 'mensagem': 'Pedido é Controle Interno!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    if not xml_cce.exists():
        return JsonResponse({'erro': True, 'mensagem': 'Arquivo XML CCe não encontrado!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    pdf = gerar_pdf_cce(empresa, nfe)
    caminho_pdf = Path(pdf)

    if caminho_pdf.exists():
        diretorio = get_path_repo(nfe, empresa)
        
        # Copia para a pasta DANFE PDF da empresa correspondente
        if Path(diretorio).is_dir():
            if not Path(diretorio + nfe.ide_nNF + '-' + nfe.nSeqEvento + '-danfeCCe.pdf').exists():
                shutil.copy(caminho_pdf, diretorio)
        else:
            return JsonResponse({'erro': True, 'mensagem': 'Pasta não encontrada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
        
        # impressora = ''

        # win32api.ShellExecute(
        #     0,
        #     'printto',
        #     caminho_pdf,
        #     f'"{impressora}"',
        #     '.',
        #     0
        # )

        if not opcao or opcao == '0':
            # caminho_pdf.unlink(missing_ok=True)
            return JsonResponse({'erro': False, 'mensagem': f'DANFE CCe gerada com sucesso!'})
        else:
            with open(caminho_pdf, "rb") as f:
                buffer = BytesIO(f.read())

            # return JsonResponse({'erro': False, 'arquivo': nome_arquivo, 'mensagem': 'Boleto gerado com sucesso!'})
            response = HttpResponse(content_type='application/pdf')
            response['Content-Disposition'] = f'inline; filename="{caminho_pdf}"'
            response.write(buffer.getvalue())
            return response
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Erro ao gerar a DANFE CCe!'})
    
@xframe_options_exempt
@csrf_exempt
def abrir_xml(request):
    if request.method != 'POST':
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})
    
    empresa_filial = request.POST.get('empresa_filial', 0)
    id_nfe = request.POST.get('id_nfe', 0)

    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    diretorio = Diretorio.objects.filter(CNPJ=empresa.emit_CNPJ, TipoArquivo='xmlAutorizado').first()
    xml_autorizado = Path(diretorio.Diretorio + nfe.ide_nNF + '-procNFe.xml')

    if int(nfe.ide_mod) == 65:
        return JsonResponse({'erro': True, 'mensagem': 'Pedido é cupom!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    if 'Lote' in nfe.status_sefaz or nfe.status_sefaz == 'NFe não enviada':
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não foi emitida!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    if nfe.ide_serie == 0:
        return JsonResponse({'erro': True, 'mensagem': 'Pedido é Controle Interno!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    if not xml_autorizado.exists():
        return JsonResponse({'erro': True, 'mensagem': 'Arquivo XML não encontrado!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    pasta_static = os.path.join(settings.BASE_DIR, 'static', 'xml')
    nome_xml = f'{nfe.ide_nNF}-procNFe.xml'
    xml_static = os.path.join(pasta_static, nome_xml)

    if not Path(pasta_static).is_dir():
        os.makedirs(pasta_static)

    shutil.copy(xml_autorizado, pasta_static)

    with open(xml_static, 'rb') as f:
        response = HttpResponse(f.read(), content_type='application/xml')
        # 'attachment' força a janela de "Salvar como"
        response['Content-Disposition'] = f'attachment; filename="{nome_xml}"'
        return response

# @api_view(['GET'])
@xframe_options_exempt
def gerar_boleto(request, empresa_filial, id_nfe):
    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    cursor = connection.cursor()

    if int(nfe.Pedido) < 100000000 and int(nfe.Pedido) > 0:
        if isEmpRio(empresa):
            if temBol(nfe, empresa):
                cursor.execute("SELECT * FROM GreenMotor.dbo.boletos WHERE CodPedido = %s AND Conta NOT LIKE %s ORDER BY NossoNum", [nfe.Pedido, 'Ometz%',])
            else:
                return JsonResponse({'erro': True, 'mensagem': 'Pedido sem boleto!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
        else:
            if temBolSemRio(nfe, empresa):
                cursor.execute("SELECT * FROM GreenMotor.dbo.boletos WHERE CodPedido = %s AND Conta NOT LIKE %s AND Conta NOT LIKE %s ORDER BY NossoNum", [nfe.Pedido, '%Rio%', 'Ometz%',])
            else:
                return JsonResponse({'erro': True, 'mensagem': 'Pedido sem boleto!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    else:
        if temBolSemRio(nfe, empresa):
            cursor.execute("SELECT * FROM Lanmax.dbo.boletos WHERE CodPedido = %s AND Conta NOT LIKE %s AND Conta NOT LIKE %s ORDER BY NossoNum", [nfe.Pedido, '%Rio%', 'Ometz%',])
        else:
            return JsonResponse({'erro': True, 'mensagem': 'Pedido sem boleto!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    rows = cursor.fetchall()
    keys = (
        'beneficiario', 'cnpj_benef', 'cod_pedido', 'razao_social', 'endereco', 'cid_est', 'cep', 'cnpj', 'vencimento', 'valor', 'conta', 'ag', 'cc', 'digito', 'carteira',
        'nosso_num', 'data_pedido', 'num_doc', 'agencia_conta', 'controle_interno', 'gerar_qrcode', 'endereco2', 'bairro', 'cidade', 'estado', 'num_parcela', 'id_location'
    )
    boletos = []

    for row in rows:
        boletos.append(dict(zip(keys, row)))

    if len(boletos) == 0:
        return JsonResponse({'erro': True, 'arquivo': None, 'mensagem': 'Pedido sem boleto ou sem Nosso Número gerado ou já foram pagos!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    if not controleInterno(int(nfe.Pedido)):
        pasta_repo = get_path_repo(nfe, empresa)

        if not Path(pasta_repo).is_dir():
            Path(pasta_repo).mkdir(parents=True, exist_ok=True)

        nome_boleto = pasta_repo + 'boletos_' + nfe.ide_nNF + '.pdf'
    else:
        pasta_boletos = os.path.join(settings.BASE_DIR, 'static', 'boletos')
        nome_boleto = os.path.join(pasta_boletos, f'boleto_{nfe.ide_nNF}.pdf')

    c = canvas.Canvas(nome_boleto, pagesize=A4)
    c.setTitle(f'Boleto {nfe.ide_nNF}')

    # path_bolecode = Constante.objects.using('lanmax').get(CodConst=207)

    for boleto in boletos:
        # QRCode Bolecode
        #  qrcode_bolecode = f'{path_bolecode.Constante}bolecode_{boleto['cod_pedido']}_{boleto['nosso_num']}.jpg'
        # status_bolecode = 0

        # if not Path(qrcode_bolecode).exists():
        #     status_bolecode = gerar_bolecode(boleto['cod_pedido'], boleto['nosso_num'])

        #     if status_bolecode != 200:
        #         return JsonResponse({'erro': True, 'arquivo': None, 'mensagem': 'Ocorreu um erro ao gerar QRCode PIX!'})

        desenhar_parcela_boleto(c, boleto)
        c.showPage()

    c.save()

    # pasta_boletos = os.path.join(settings.BASE_DIR, 'static', 'boletos')
    # nome_boleto = os.path.join(pasta_boletos, f'boleto_{nfe.ide_nNF}.pdf')

    # shutil.copy(nome_arquivo, nome_boleto)

    with open(nome_boleto, "rb") as f:
        buffer = BytesIO(f.read())

    # return JsonResponse({'erro': False, 'arquivo': nome_arquivo, 'mensagem': 'Boleto gerado com sucesso!'})
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{nome_boleto}"'
    response.write(buffer.getvalue())
    return response

@csrf_exempt
def gerar_pix(request):
    if request.method != 'POST':
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

    cod_pedido = int(request.POST.get('pedido'))
    num_parcela = request.POST.get('parcela')
    valor = request.POST.get('valor')

    cursor = connection.cursor()

    if cod_pedido <= 9999999:
        cursor.execute(
            "SELECT c.RazaoSocial, c.CNPJ, pa.Vencimento, pa.Conta, p.StatusPed, p.Equipe FROM GreenMotor.dbo.Pagamentos pa INNER JOIN GreenMotor.dbo.Pedidos p ON pa.CodPedido = p.CodPedido " \
            "INNER JOIN GreenMotor.dbo.Clientes c ON p.CodCliente = c.CodCliente " \
            "WHERE (p.StatusPed = %s OR p.StatusPed LIKE %s OR p.StatusPed LIKE %s) AND pa.CodPedido = %s AND pa.NumParcela = %s AND pa.Forma = %s AND pa.Status IS NULL",
            ['Inicial', 'Pend%', 'Aprov%', cod_pedido, num_parcela, 'Pix',]
        )

        txid = f'{str(cod_pedido)}{uuid.uuid4().hex[:28].upper()}'
    else:
        cursor.execute(
            "SELECT c.RazaoSocial, c.CNPJ, pa.Vencimento, pa.Conta, p.StatusPed, p.Equipe FROM Lanmax.dbo.Pagamentos pa INNER JOIN Lanmax.dbo.Pedidos p ON pa.CodPedido = p.CodPedido " \
            "INNER JOIN Lanmax.dbo.Clientes c ON p.CodCliente = c.CodCliente " \
            "WHERE (p.StatusPed = %s OR p.StatusPed LIKE %s OR p.StatusPed LIKE %s) AND pa.CodPedido = %s AND pa.NumParcela = %s AND pa.Forma = %s AND pa.Status IS NULL",
            ['Inicial', 'Pend%', 'Aprov%', cod_pedido, num_parcela, 'Pix',]
        )

        txid = f'{str(cod_pedido)}{uuid.uuid4().hex[:26].upper()}'

    result = cursor.fetchone()

    if not result:
        return JsonResponse({'erro': True, 'mensagem': 'Título PIX não encontrado!'})

    keys = ('razao_social', 'cnpj', 'vencimento', 'conta', 'status_ped', 'equipe')
    titulo_pix = dict(zip(keys, result))

    if titulo_pix.get('equipe') == 1 and ('Aprov' in titulo_pix.get('status_ped')):
        return JsonResponse({'erro': True, 'mensagem': 'Não é possível gerar PIX para pedido de Máquinas com status Aprovado!'})

    if titulo_pix.get('equipe') in(9,100) and ('Aprov' not in titulo_pix.get('status_ped')):
        return JsonResponse({'erro': True, 'mensagem': 'Não é possível gerar PIX para pedido de Peças com status diferente de Aprovado!'})

    conta_lanmax = Conta.objects.using('lanmax').get(Conta=titulo_pix.get('conta'))
    empresa_filial = EmpresaFilial.objects.using('lanmax').get(empresa_filial=conta_lanmax.Empresa)
    url = "https://secure.api.itau/pix_recebimentos/v2/cob/" + txid
    token_itau = get_token_itau(conta_lanmax.Empresa)

    if not token_itau:
        return JsonResponse({'erro': True, 'mensagem': 'Token Itaú não foi gerado!'})
    
    print(titulo_pix.get('vencimento').date())

    vencimento = datetime.combine(titulo_pix.get('vencimento').date(), time(23, 59, 59))
    diferenca = vencimento - datetime.now()
    expiracao = int(diferenca.total_seconds())

    cgc_devedor = str(titulo_pix.get('cnpj')).zfill(14) if len(str(titulo_pix.get('cnpj'))) > 11 else str(titulo_pix.get('cnpj')).zfill(11)
    strjson_cgc_devedor = '"cnpj": "'+cgc_devedor+'",' if len(cgc_devedor) > 11 else '"cpf": "'+cgc_devedor+'",'

    headers = {
        'x-itau-apikey': '96decebf-5c47-4410-95bf-0c4b803e4bb2',
        'x-itau-correlationID': 'bc4d8712-904a-47af-a3a0-63751ddb7e56',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'Authorization': 'Bearer ' + token_itau
    }

    data = '{' \
        '"calendario": {"expiracao": "'+str(expiracao)+'"},' \
        '"devedor": {' + strjson_cgc_devedor + '"nome": "'+titulo_pix.get('razao_social')+'"},' \
        '"valor": {"original": "'+str(valor)+'"},' \
        '"chave": "'+empresa_filial.cnpj+'"' \
    '}'

    print(data)

    r = requests.put(url, data=data, headers=headers, cert=(conta_lanmax.caminho_arquivo_crt, conta_lanmax.caminho_arquivo_key))

    print(data, r.status_code, r.text)

    if r.status_code == 201:
        pix_json = json.loads(r.text)
        pasta_pix = os.path.join(settings.BASE_DIR, 'static', 'pix')
        arquivo_pix = os.path.join(pasta_pix, f'pix_{cod_pedido}_{datetime.now().strftime('%d%m%Y_%H%M%S')}.txt')

        with open(arquivo_pix, 'w', encoding='utf-8') as f:
            f.write(r.text)
        
        if cod_pedido <= 9999999:
            cursor.execute(
                'UPDATE GreenMotor.dbo.Pagamentos SET txid = %s, pixCopiaECola = %s WHERE CodPedido = %s AND NumParcela = %s AND Forma = %s',
                [pix_json.get('txid'), pix_json.get('pixCopiaECola'), cod_pedido, num_parcela, 'PIX']
            )
        else:
            cursor.execute(
                'UPDATE Lanmax.dbo.Pagamentos SET txid = %s, pixCopiaECola = %s WHERE CodPedido = %s AND NumParcela = %s AND Forma = %s',
                [pix_json.get('txid'), pix_json.get('pixCopiaECola'), cod_pedido, num_parcela, 'PIX']
            )

        connection.commit()

        return JsonResponse({'erro': False, 'mensagem': 'PIX gerado com sucesso!'})

    return JsonResponse({'erro': True, 'mensagem': 'Ocorreu um erro ao gerar a chave PIX.'})

@csrf_exempt
def consulta_pix(request, conta, inicio, fim):
    conta_lanmax = Conta.objects.using('lanmax').get(Conta=conta)
    empresa = EmpresaFilial.objects.using('lanmax').get(empresa_filial=conta_lanmax.Empresa)
    id_conta = f'60701190{str(conta_lanmax.Ag).zfill(4)}{str(conta_lanmax.CC).zfill(13)}'
    url = f"https://secure.api.itau/pix_recebimentos/v2/pix?inicio={inicio}&fim={fim}"
    token_itau = get_token_itau(conta_lanmax.Empresa)

    headers = {
        # 'x-itau-correlationID': 'bc4d8712-904a-47af-a3a0-63751ddb7e56',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'Authorization': 'Bearer ' + token_itau
    }

    r = requests.get(url, headers=headers, cert=(conta_lanmax.caminho_arquivo_crt, conta_lanmax.caminho_arquivo_key))

    print(r.status_code, r.text, url)

    if r.status_code == 200:
        with open('C:\\Users\\rmizukosi.GRUPOLANMAX\\Desktop\\consulta.txt', 'w', encoding='utf-8') as f:
            f.write(r.text)

        return JsonResponse({'erro': False, 'mensagem': 'Sucesso!'})

@csrf_exempt
def consulta_pix_by_id(request, conta, txid):
    conta_lanmax = Conta.objects.using('lanmax').get(Conta=conta)
    url = "https://secure.api.itau/pix_recebimentos/v2/cob/" + txid
    token_itau = get_token_itau(conta_lanmax.Empresa)

    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'Authorization': 'Bearer ' + token_itau
    }

    r = requests.get(url, headers=headers, cert=(conta_lanmax.caminho_arquivo_crt, conta_lanmax.caminho_arquivo_key))

    if r.status_code == 200:
        print(r.text)
        dados = json.loads(r.text)

        horario_pagamento = ''

        if "pix" in dados and len(dados["pix"]) > 0:
            primeiro_pix = dados["pix"][0]
            
            # 2. Verifica se o campo "horario" existe dentro desse item do Pix
            if "horario" in primeiro_pix:
                horario_pagamento = dados['pix'][0]['horario']

        return JsonResponse(
            {
                'erro': False,
                'status': dados.get("status"),
                'chave': dados.get('chave'),
                'txid': dados.get('txid'),
                'pixCopiaECola': dados.get('pixCopiaECola'),
                'valor': dados['valor']['original'],
                'horario': horario_pagamento
            }
        )
    else:
        return JsonResponse({'erro': True, 'mensagem': r.text}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
@csrf_exempt
def consulta_boletos(request, conta, data):
    conta_lanmax = Conta.objects.using('lanmax').get(Conta=conta)
    empresa = EmpresaFilial.objects.using('lanmax').get(empresa_filial=conta_lanmax.Empresa)
    id_francesa = f'{str(conta_lanmax.Ag).zfill(4)}{str(conta_lanmax.CC).zfill(7)}{conta_lanmax.Digito}'
    url = f"https://boletos.cloud.itau.com.br/boletos/v3/francesas/{id_francesa}/movimentacoes?data={data}&tipoMovimentacao=liquidacoes&nossoNumero=70529145"
    print(url)
    token_itau = get_token_itau(conta_lanmax.Empresa)

    headers = {
        'x-itau-apikey': '96decebf-5c47-4410-95bf-0c4b803e4bb2',
        'x-itau-correlationID': 'e75590c2-057c-4697-b993-317aa2e1591e',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'Authorization': 'Bearer ' + token_itau
    }

    r = requests.get(url, headers=headers, cert=(conta_lanmax.caminho_arquivo_crt, conta_lanmax.caminho_arquivo_key))

    print(r.status_code, r.text)

    if r.status_code == 200:
        with open('C:\\Users\\rmizukosi.GRUPOLANMAX\\Desktop\\consulta.txt', 'w', encoding='utf-8') as f:
            f.write(r.text)

        return JsonResponse({'erro': False, 'mensagem': 'Sucesso!'})

@csrf_exempt
def cancelar_pix(request):
    cancelar_chave_pix()
    # consulta_pix_by_id()
    return JsonResponse({'erro': False, 'mensagem': 'Sucesso!'})

@api_view(['POST'])
@csrf_exempt
def transmitir_nfce(request):
    if request.method != 'POST':
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

    id_nfe = int(request.POST.get('id'))
    empresa_filial = int(request.POST.get('empresa'))

    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
        nome_tabela_itens = apps.get_model('nfe_util', empresa.TabelaItens)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    if controleInterno(int(nfe.Pedido)):
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Pedido é Controle Interno!'})
    
    if nfe.ide_mod != 65:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Modelo da NF-e diferente de 65!'})
    
    if 'Aut' in nfe.status_sefaz or 'Carta' in nfe.status_sefaz or 'Canc' in nfe.status_sefaz:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'NFC-e já foi emitida!'})
    
    try:
        nfe_itens = nome_tabela_itens.objects.filter(id_nfe=id_nfe).order_by('id_item')
    except nome_tabela_itens.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Itens da Nota Fiscal não encontrada!'})

    status = consulta_status_2g(empresa)
    
    if status[0] != 107 and int(nfe.ide_tpEmis) == 1:
        return JsonResponse({'erro': True, 'status': status[0], 'mensagem': status[3]})
    
    cursor = connection.cursor()

    if int(nfe.Pedido) < 100000000 and int(nfe.Pedido) > 0:
        cursor.execute('EXEC dbo.ajustaVencto_GM %s', [int(nfe.Pedido),])
    elif int(nfe.Pedido) >= 100000000:
        cursor.execute('EXEC dbo.ajustaVencto %s', [int(nfe.Pedido),])

    result = cursor.fetchone()
        
    if result[0] != 0:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': result[1]})
    
    nfe.Transmitir = True
    nfe.DataEmissao = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    nfe.save()
    nfe.refresh_from_db()
    
    status_chave_acesso = gera_chave_acesso(nfe, empresa)

    if status_chave_acesso == 5601:
        gera_xml(nfe, nfe_itens, empresa)
        assina_nfce(nfe, empresa)
        status_retorno, msg_retorno = envia_nfe_sincrono(request, nfe, empresa)

        if status_retorno == 100:
            gera_qrcode(nfe, empresa)

            cursor.execute('SELECT fp.Descricao,f.pagamento_vPag FROM FormasPagto_NFE f INNER JOIN FormasPagto fp ON f.pagamento_tPag = fp.Codigo WHERE id_nfe = %s AND ide_serie = %s ORDER BY f.pagamento_nForma', [nfe.id_nfe, nfe.ide_serie,])

            rows = cursor.fetchall()

            keys = ('descricao', 'valor')
            formas_pagto = []

            for row in rows:
                formas_pagto.append(dict(zip(keys, row)))
            
            pasta_cupons = os.path.join(settings.BASE_DIR, 'static', 'relatorios')
            nome_cupom_static = os.path.join(pasta_cupons, f'cupom_{nfe.ide_nNF}.pdf')
            nome_cupom = get_path_repo(nfe, empresa) + f'cupom_{nfe.ide_nNF}.pdf'

            desenhar_cupom(empresa, nfe, nfe_itens, formas_pagto)

            if Path(nome_cupom_static).is_file():
                shutil.copy(nome_cupom_static, nome_cupom)
            #     impressora = ''

            #     win32api.ShellExecute(
            #         0,
            #         'printto',
            #         nome_cupom,
            #         f'"{impressora}"',
            #         '.',
            #         0
            #     )

                return JsonResponse({'erro': False, 'status': 100, 'mensagem': 'Baixa do pedido no sistema realizado com sucesso!'})
            else:
                return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Cupom não foi gerado!'})

            # return JsonResponse({'erro': False, 'status': 100, 'mensagem': 'Baixa do pedido no sistema realizado com sucesso!'})
        else:
            nfe.frg_xml = msg_retorno
            # nfe.status_sefaz = 'Lote recebido com sucesso'
            nfe.XML_Transmitido = True
            nfe.save()
            nfe.refresh_from_db()
            return JsonResponse({'erro': True, 'status': status_retorno, 'mensagem': msg_retorno})
    else:
        return JsonResponse({'erro': True, 'status': status_chave_acesso, 'mensagem': 'Erro ao gerar a chave de acesso!'})

@api_view(['POST'])
#@shared_task
@csrf_exempt
def transmitir_nfe(request):
    if request.method != 'POST':
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

    id_nfe = int(request.POST.get('id'))
    empresa_filial = int(request.POST.get('empresa'))

    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
        nome_tabela_itens = apps.get_model('nfe_util', empresa.TabelaItens)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    if controleInterno(int(nfe.Pedido)):
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Pedido é Controle Interno!'})
    
    if nfe.ide_mod != 55:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Modelo da NF-e diferente de 55!'})
    
    if nfe.ide_nNF == '0' or len(nfe.ide_nNF) < 9:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Número de nota inválido!'})
    
    if 'Aut' in nfe.status_sefaz or 'Carta' in nfe.status_sefaz or 'Canc' in nfe.status_sefaz:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'NF-e já foi emitida!'})
    
    try:
        nfe_itens = nome_tabela_itens.objects.filter(id_nfe=id_nfe).order_by('id_item')
    except nome_tabela_itens.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Itens da Nota Fiscal não encontrada!'})

    status = consulta_status_2g(empresa)

    if status[0] != 107 and int(nfe.ide_tpEmis) == 1:
        print('passou')
        return JsonResponse({'erro': True, 'status': status[0], 'mensagem': status[3]})
    
    cursor = connection.cursor()

    if int(nfe.Pedido) >= 100000000:
        cursor.execute('SELECT dbo.ValidaRegistrador(%s)', [nfe.Pedido, ])
        result = cursor.fetchone()
        
        if result[0] != '':
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': result[0]})
        
        cursor.execute('SELECT dbo.ValidaPedVinculados(%s)', [nfe.Pedido,])
        result = cursor.fetchone()

        if result[0] != '':
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': result[0]})
    
    if int(nfe.Pedido) < 100000000 and int(nfe.Pedido) > 0:
        pedido = Pedido.objects.using('greenmotor').get(cod_pedido=nfe.Pedido)
        cursor.execute('EXEC dbo.ajustaVencto_GM %s', [int(nfe.Pedido),])

        result = cursor.fetchone()
        
        if result[0] != 0:
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': result[1]})
    elif int(nfe.Pedido) >= 100000000:
        pedido = Pedido.objects.using('lanmax').get(cod_pedido=nfe.Pedido)
        cursor.execute('EXEC dbo.ajustaVencto %s', [int(nfe.Pedido),])

        result = cursor.fetchone()
        
        if result[0] != 0:
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': result[1]})
    
    if int(nfe.Pedido) > 0:
        if pedido.cod_oper in(1,3,8,14):
            atualiza_dimensoes_caixa(nfe)

    if int(nfe.Pedido) > 0:
        if pedido.cod_oper in(1,3,8,14):
            if nfe.ide_idDest != 3 and not is_suframa(nfe.id_nfe, empresa.ide_serie):
                total_pedido = round(float(pedido.vdnf + pedido.total_icms_st + pedido.valor_frete + pedido.total_ipi), 2)

                if total_pedido != round(nfe.TotalICMS_vNF, 2):
                    return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Total da NF-e difere do total do pedido!'})

    nfe.Transmitir = True
    nfe.DataEmissao = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    nfe.save()
    nfe.refresh_from_db()
    
    status_chave_acesso = gera_chave_acesso(nfe, empresa)
    gnre = False
    difal = False
    fcp = False
    boleto = False

    if status_chave_acesso == 5601:
        gera_xml(nfe, nfe_itens, empresa)
        status_retorno, msg_retorno = envia_nfe_sincrono(request, nfe, empresa)

        if status_retorno == 100:
            if tem_gnre(id_nfe, empresa.ide_serie):
                gnre = True

            if gera_difal(id_nfe, empresa.ide_serie):
                difal = True

            if gera_fcp(id_nfe, empresa.ide_serie):
                fcp = True

            gerar_danfe(request, empresa_filial, id_nfe)

            if temBol(nfe, empresa):
                gerar_boleto(request, empresa_filial, id_nfe)
                boleto = True

            return JsonResponse({'erro': False, 'tem_boleto': boleto, 'tem_gnre': gnre, 'tem_difal': difal, 'tem_fcp': fcp, 'status': status_retorno, 'mensagem': 'Baixa do pedido no sistema realizado com sucesso!'})
        else:
            nfe.frg_xml = msg_retorno
            # nfe.status_sefaz = 'Lote recebido com sucesso'
            nfe.XML_Transmitido = True
            nfe.save()
            nfe.refresh_from_db()
            return JsonResponse({'erro': True, 'status': status_retorno, 'mensagem': msg_retorno})
    else:
        return JsonResponse({'erro': True, 'status': status_chave_acesso, 'mensagem': 'Erro ao gerar a chave de acesso!'})

def tem_boleto(request, empresa_filial, id_nfe):
    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    if temBol(nfe, empresa):
        return JsonResponse({'erro': False, 'tem_bol': True, 'mensagem': 'Tem boleto'})
    else:
        return JsonResponse({'erro': False, 'tem_bol': False, 'mensagem': 'Não tem boleto'})

@api_view(['POST'])
@csrf_exempt
def carta_correcao(request):
    if request.method != 'POST':
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

    id_nfe = int(request.POST.get('id'))
    empresa_filial = int(request.POST.get('empresa'))
    justificativa = request.POST.get('justificativa')

    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    if 'Aut' not in nfe.status_sefaz and 'Carta' not in nfe.status_sefaz:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'NF-e não está como Autorizada!'})
    
    if not justificativa:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Justificativa não foi informada!'})
    
    if nfe.nSeqEvento:
        if int(nfe.nSeqEvento) > 20:
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Número de CCe atingido!'})
    
    if len(justificativa) < 15:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Necessário informar o texto da correção com mínimo 15 caracteres!'})
    
    if len(justificativa) > 1000:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'O texto da correção deve ter até 1000 caracteres!'})
    
    nfe.CCe = True
    nfe.xJust = remove_acentos(justificativa.strip())
    nfe.save()
    nfe.refresh_from_db()

    status, msg_retorno = gera_cce(request, nfe, empresa)

    if status == 135:
        nfe.CCe = False
        nfe.save()
        nfe.refresh_from_db()

        gerar_danfe_cce(request, empresa_filial, id_nfe, 0)

        return JsonResponse({'erro': False, 'status': status, 'mensagem': 'CC-e gerada com sucesso!'})
    else:
        return JsonResponse({'erro': True, 'status': status, 'mensagem': msg_retorno})

@api_view(['POST'])
@csrf_exempt
def cancelar_nfe(request):
    if request.method != 'POST':
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

    id_nfe = int(request.POST.get('id'))
    empresa_filial = int(request.POST.get('empresa'))
    justificativa = request.POST.get('justificativa')

    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Nota Fiscal não encontrada!'})

    data_faturamento_str = nfe.dhRecbto[:19].replace('T', ' ')
    data_faturamento = datetime.strptime(data_faturamento_str, '%Y-%m-%d %H:%M:%S')
    hoje = datetime.now()
    diferenca = hoje - data_faturamento
    passou_prazo = diferenca > timedelta(hours=23, minutes=55)

    if passou_prazo:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Passou o prazo de cancelamento (24 horas)!'})
    
    if not justificativa:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Justificativa não foi informada!'})
    
    if 'Aut' not in nfe.status_sefaz and 'Carta' not in nfe.status_sefaz:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'NF-e não está como Autorizada!'})
    
    if 'Canc' in nfe.status_sefaz:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'NF-e já foi cancelada!'})

    if len(justificativa) < 15:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Justificativa deve ter no mínimo 15 caracteres!'})

    nfe.Cancelar = True
    nfe.xJust = remove_acentos(justificativa.strip())
    nfe.save()
    nfe.refresh_from_db()
    
    status, msg_retorno = cancela_nfe(request, nfe, empresa)

    if status == 135 or status == 155:
        nfe.Cancelar = False
        nfe.save()
        nfe.refresh_from_db()

        return JsonResponse({'erro': False, 'status': status, 'mensagem': 'Cancelamento realizado com sucesso!'})
    else:
        return JsonResponse({'erro': True, 'status': status, 'mensagem': msg_retorno})
    
@api_view(['POST'])
@csrf_exempt
def inutilizar_nfe(request):
    if request.method != 'POST':
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

    empresa_filial = int(request.POST.get('empresa'))
    num_nfe = request.POST.get('nfe', '')
    ide_mod = request.POST.get('modelo', '')

    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.TabelaInut)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Empresa não encontrada!'})
    
    if num_nfe == '':
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Não foi informado o número a ser inutilizado!'})
    
    if not num_nfe.isdigit():
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Número da nota inválido!'})
    
    num_nfe = str(num_nfe).zfill(9)

    try:
        nfe_inut = nome_tabela.objects.filter(nroNFeInicial=num_nfe, Modelo=ide_mod).first()
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    if ide_mod != '55' and ide_mod != '65':
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Modelo da nota inválido!'})
    
    if not nfe_inut:
        nfe_inut, criado = nome_tabela.objects.get_or_create(
            status_sefaz = None,
            nProtocoloInut = None,
            dProtocoloInut = None,
            procInutNFe = None,
            justificativa = 'OCORREU UMA FALHA NO SISTEMA QUE PULOU A SEQUENCIA DE NUMERACAO',
            cStat = None,
            nroNFeInicial = num_nfe,
            nroNFeFinal = num_nfe,
            Modelo = ide_mod
        )

        if not criado:
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Ocorreu um erro ao criar um novo registro!'})
    
    status, msg_retorno = inutiliza_nfe(nfe_inut, empresa)

    if status == 102:
        return JsonResponse({'erro': False, 'status': status, 'mensagem': 'Inutilização realizada com sucesso!'})
    else:
        return JsonResponse({'erro': True, 'status': status, 'mensagem': msg_retorno})
    
@api_view(['POST'])
@csrf_exempt
def gerar_gnre(request):
    if request.method != 'POST':
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

    id_nfe = int(request.POST.get('id', 0))
    empresa_filial = int(request.POST.get('empresa', 0))
    receita = int(request.POST.get('receita', 0))
    detalhamento_receita = request.POST.get('detalhamento-receita', '')
    data_vencimento = request.POST.get('data-vencimento')
    data_pagamento = request.POST.get('data-pagamento')

    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    if 'Aut' not in nfe.status_sefaz and 'Carta' not in nfe.status_sefaz:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'NF-e não está como Autorizada!'})
    
    if receita == 100099:
        tipo = 'ST'
    elif receita == 100102:
        tipo = 'DIFAL'
    elif receita == 100129:
        tipo = 'FCP'
    else:
        tipo = ''

    if int(nfe.Pedido) < 100000000:
        gnre_pagamento = GNRE_Pagamentos.objects.using('greenmotor').filter(CodPedido=nfe.Pedido, Tipo=tipo, NFe=nfe.ide_nNF).first()
    else:
        gnre_pagamento = GNRE_Pagamentos.objects.using('lanmax').filter(CodPedido=nfe.Pedido, Tipo=tipo, NFe=nfe.ide_nNF).first()

    if not gnre_pagamento:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': f'Registro não encontrado em GNRE Pagamentos!'})
    
    if gnre_pagamento.Status == 10:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': f'GNRE do pedido {nfe.Pedido} já foi pago!'})
    
    gnre = tem_gnre(nfe.id_nfe, empresa.ide_serie)
    
    if gnre or tem_difal(nfe.id_nfe, empresa.ide_serie):
        if not receita:
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Necessário informar receita!'})
        
        rec = GNRE_Receitas.objects.filter(UF=nfe.dest_UF, Codigo=receita)

        if not rec.exists():
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'UF Favorecida não atende a receita informada!'})

        dr = GNRE_DetalhamentoReceitas.objects.filter(UF=nfe.dest_UF, Receita=receita)

        if dr.exists():
            if not detalhamento_receita:
                return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Necessário informar o detalhamento da Receita!'})
        else:
            detalhamento_receita = None

        if not data_vencimento:
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Necessário informar data de vencimento!'})
        
        if not data_pagamento:
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Necessário informar data de pagamento!'})

        if int(nfe.Pedido) < 100000000:
            pedido = Pedido.objects.using('greenmotor').get(cod_pedido=nfe.Pedido)
        else:
            pedido = Pedido.objects.using('lanmax').get(cod_pedido=nfe.Pedido)

        if receita == 100099:
            nro_recibo = pedido.gnre_protocolo
        elif receita == 100102:
            nro_recibo = pedido.difal_protocolo
        elif receita == 100129:
            nro_recibo = pedido.fcp_protocolo
        else:
            nro_recibo = ''

        status_busca_gnre = 0

        if nro_recibo is None or nro_recibo == '':
            gera_xmlgnre(nfe, empresa, receita, detalhamento_receita, data_vencimento, data_pagamento)
            status_envia_gnre, nro_recibo = envia_gnre(nfe, empresa, receita)

            if status_envia_gnre == 100:
                t.sleep(5)
                status_busca_gnre = busca_gnre(request, nfe, empresa, nro_recibo, receita)
            else:
                return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Erro ao gerar GNRE!'})
        else:
            status_busca_gnre = busca_gnre(request, nfe, empresa, nro_recibo, receita)
                
        if status_busca_gnre == 402:
            return JsonResponse({'erro': False, 'status': 100, 'mensagem': 'GNRE gerado com sucesso!'})
        else:
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Erro ao buscar GNRE!'})
    else:
        return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'NF-e não possui ST ou DIFAL!'})

@api_view(['POST'])
@csrf_exempt
def enviar_email_nfe(request):
    if request.method != 'POST':
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

    empresa_filial = request.POST.get('empresa_filial', 0)
    id_nfe = request.POST.get('id_nfe', 0)
    
    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    if int(nfe.Pedido) < 100000000 and int(nfe.Pedido) > 0:
        db = 'greenmotor'
    else:
        db = 'lanmax'
    
    if 'Aut' not in nfe.status_sefaz and 'Carta' not in nfe.status_sefaz and nfe.status_sefaz != 'COB faturada':
        return JsonResponse({'erro': True, 'mensagem': 'NF-e não está autorizada!'})
    
    try:
        lista_emails = nfe.dest_eMail.split(';')

        for e in lista_emails:
            info = validate_email(e.strip(), check_deliverability=False)
        # email_cliente = info.normalized
    except EmailNotValidError as e:
        if 'shopee+' in nfe.dest_eMail or 'magalu+' in nfe.dest_eMail or 'ml+' in nfe.dest_eMail or nfe.dest_eMail == 'NaoInformado' or nfe.dest_eMail == '@':
            nfe.ECFRef_mod = 0
        else:
            nfe.ECFRef_mod = 3

        nfe.save()
        nfe.refresh_from_db()
        
        return JsonResponse({'erro': True, 'mensagem': str(e)})
    
    # pag_ometz = Pagamento.objects.using(db).filter(cod_pedido=nfe.Pedido, conta='Ometz-I', forma='BOL')
    pagto = Pagamento.objects.using(db).filter(cod_pedido=nfe.Pedido)

    if controleInterno(int(nfe.Pedido)) and not pagto.exists():
        nfe.ECFRef_mod = 0
        nfe.save()
        nfe.refresh_from_db()

        return JsonResponse({'erro': False, 'mensagem': 'Controle Interno sem forma de pagamento!'})

    # if pag_ometz.exists() and not pagto.exists():
    #     return JsonResponse({'erro': True, 'mensagem': 'Pedido só com boleto Ometz!'})
    
    cursor = connection.cursor()

    if int(nfe.Pedido) < 100000000 and int(nfe.Pedido) > 0:
        cursor.execute('EXEC GreenMotor.dbo.Pedido_Orcamento %s, %s', [nfe.Pedido, 0])
    else:
        cursor.execute('EXEC Lanmax.dbo.Pedido_Orcamento %s, %s', [nfe.Pedido, 0])

    rows = cursor.fetchall()
    rows_ordenados = sorted(rows, key=lambda x: x[4])

    keys = ('cod_pedido', 'func_comissao', 'valor_total', 'observacoes', 'valor_frete', 'nome_prod', 'descricao', 
            'quantidade', 'valor_unit_ref', 'valor_unit_prom', 'valor_item_ref', 'valor_item_prom', 'aliq_ipi',
            'nome', 'razao_social', 'cnpj', 'inscricao_estadual', 'nome_contato', 'cargo_contato', 'logradouro',
            'numero', 'bairro', 'municipio', 'estado', 'cep', 'telefone', 'telefone2', 'celular', 'email', 
            'mnemonico', 'total_icms_st', 'e_razao_social', 'e_endereco', 'e_cep', 'e_cnpj', 'e_contato', 
            'valor_unit_st', 'total_ipi', 'nacional', 'transportadora', )
    
    orcamentos = [dict(zip(keys, row)) for row in rows_ordenados]

    if int(nfe.Pedido) < 100000000 and int(nfe.Pedido) > 0:
        cursor.execute('SELECT CodPedido, Vencimento, NumParcela, Valor_, Forma, Status, DataDeposito, Obs, Conta FROM GreenMotor.dbo.Pagamentos Where CodPedido = %s ORDER BY Vencimento', [nfe.Pedido, ])
    else:
        cursor.execute('SELECT CodPedido, Vencimento, NumParcela, Valor_, Forma, Status, DataDeposito, Obs, Conta FROM Lanmax.dbo.Pagamentos Where CodPedido = %s ORDER BY Vencimento', [nfe.Pedido, ])
    
    rows = cursor.fetchall()
    keys = ('cod_pedido', 'vencimento', 'num_parcela', 'valor', 'forma', 'status', 'data_deposito', 'obs', 'conta')

    pagamentos = [dict(zip(keys, row)) for row in rows]

    caminho_pdf = gerar_pdf_orcamento(request, orcamentos, pagamentos, nfe.Pedido)
    caminho_anexo = '\\\\192.168.10.235\\Database\\Anexos\\'

    if Path(caminho_pdf).exists():
        arquivo_pedido = 'pedido_' + nfe.Pedido + '.pdf'
        xml_autorizado = nfe.ide_nNF + '-procNFe.xml'
        danfe = nfe.ide_nNF + '-danfe.pdf'
        boleto = 'boletos_' + nfe.ide_nNF + '.pdf'
        dest_CNPJ = nfe.dest_CNPJ if nfe.dest_CNPJ else ''
        dest_CPF = nfe.dest_CPF if nfe.dest_CPF else ''

        if controleInterno(int(nfe.Pedido)):
            anexos = caminho_anexo + arquivo_pedido
        else:
            anexos = caminho_anexo + arquivo_pedido + ';' + caminho_anexo + xml_autorizado + ';' + caminho_anexo + danfe

        if dest_CNPJ == '':
            senha = dest_CPF[:5]
        elif dest_CPF == '':
            senha = dest_CNPJ[:5]
        else:
            senha = ''

        senha_mestre = 'L@nM@x*$30'

        if not controleInterno(int(nfe.Pedido)):
            if Path(get_path_repo(nfe, empresa) + danfe).exists():
                if temBol(nfe, empresa):
                    proteger_pdf(get_path_repo(nfe, empresa) + danfe, caminho_anexo + danfe, senha, senha_mestre)
                else:
                    shutil.copy(get_path_repo(nfe, empresa) + danfe, caminho_anexo + danfe)

        if temBol(nfe, empresa):
            proteger_pdf(caminho_pdf, caminho_anexo + arquivo_pedido, senha, senha_mestre)
        else:
            shutil.copy(caminho_pdf, caminho_anexo + arquivo_pedido)

        if not controleInterno(int(nfe.Pedido)):
            if Path(get_path_repo(nfe, empresa) + xml_autorizado).exists() and not controleInterno(int(nfe.Pedido)):
                shutil.copy(get_path_repo(nfe, empresa) + xml_autorizado, caminho_anexo + xml_autorizado)

        Path(caminho_pdf).unlink(missing_ok=True)

        envimsmBol = empresa.envimsmBol.replace('#destinatario#', nfe.dest_xNome.strip())

        if controleInterno(int(nfe.Pedido)):
            cnpj_formatado = f'{empresa.emit_CNPJ[:2]}.{empresa.emit_CNPJ[2:5]}.{empresa.emit_CNPJ[5:8]}/{empresa.emit_CNPJ[8:12]}-{empresa.emit_CNPJ[12:]}'
            envimsm = empresa.envimsmCob.replace('#pedido#', nfe.Pedido).replace('#emitente#', empresa.emit_xNome).replace('#CNPJ#', cnpj_formatado)
        else:
            envimsm = empresa.envimsm.replace('#emitente#', empresa.emit_xNome).replace('#nNFE#', nfe.ide_nNF).replace('#situacao#', nfe.status_sefaz)

        if (controleInterno(int(nfe.Pedido)) and Path(caminho_anexo + arquivo_pedido).exists()) or (not controleInterno(int(nfe.Pedido)) and Path(caminho_anexo + arquivo_pedido).exists() and Path(caminho_anexo + xml_autorizado).exists() and Path(caminho_anexo + danfe).exists()):
            if temBol(nfe, empresa):
                cc = 'renan@lanmax.com.br,financeiro.lanmax@lanmax.com.br,cobranca@lanmax.com.br'
                # cc = ''
                corpo_email = envimsmBol + '\n\n' + envimsm

                pasta_boletos = Diretorio.objects.filter(CNPJ=empresa.emit_CNPJ, TipoArquivo='cob').first()
                nome_boleto = os.path.join(pasta_boletos.Diretorio, f'boleto_{nfe.ide_nNF}.pdf')

                cursor = connection.cursor()

                if int(nfe.Pedido) < 100000000 and int(nfe.Pedido) > 0:
                    cursor.execute('SELECT * FROM GreenMotor.dbo.boletos WHERE CodPedido = %s ORDER BY NossoNum', [nfe.Pedido,])
                else:
                    cursor.execute('SELECT * FROM Lanmax.dbo.boletos WHERE CodPedido = %s ORDER BY NossoNum', [nfe.Pedido,])

                rows = cursor.fetchall()
                keys = (
                    'beneficiario', 'cnpj_benef', 'cod_pedido', 'razao_social', 'endereco', 'cid_est', 'cep', 'cnpj', 'vencimento', 'valor', 'conta', 'ag', 'cc', 'digito', 'carteira',
                    'nosso_num', 'data_pedido', 'num_doc', 'agencia_conta', 'controle_interno', 'gerar_qrcode', 'endereco2', 'bairro', 'cidade', 'estado', 'num_parcela', 'id_location'
                )
                boletos = []

                for row in rows:
                    boletos.append(dict(zip(keys, row)))

                c = canvas.Canvas(nome_boleto, pagesize=A4)
                c.setTitle(f'Boleto {nfe.ide_nNF}')

                # path_bolecode = Constante.objects.using('lanmax').get(CodConst=207)

                for bol in boletos:
                    # QRCode Bolecode
                    #  qrcode_bolecode = f'{path_bolecode.Constante}bolecode_{boleto['cod_pedido']}_{boleto['nosso_num']}.jpg'
                    # status_bolecode = 0

                    # if not Path(qrcode_bolecode).exists():
                    #     status_bolecode = gerar_bolecode(boleto['cod_pedido'], boleto['nosso_num'])

                    #     if status_bolecode != 200:
                    #         return JsonResponse({'erro': True, 'arquivo': None, 'mensagem': 'Ocorreu um erro ao gerar QRCode PIX!'})

                    desenhar_parcela_boleto(c, bol)
                    c.showPage()

                c.save()

                if Path(nome_boleto).exists():
                    proteger_pdf(nome_boleto, caminho_anexo + boleto, senha, senha_mestre)
                    Path(nome_boleto).unlink(missing_ok=True)

                anexos += ';' + caminho_anexo + boleto

                if not Path(caminho_anexo + boleto).exists():
                    return JsonResponse({'erro': True, 'mensagem': 'PDF Boleto não encontrado!'})
            else:
                cc = 'renan@lanmax.com.br'
                corpo_email = envimsm

            if int(nfe.Pedido) < 100000000 and int(nfe.Pedido) > 0:
                novo_email = EmailsAEnviar.objects.using(db).get_or_create(
                    # email_to='renan@lanmax.com.br',
                    email_to=nfe.dest_eMail.replace(';', ','),
                    email_cc=cc,
                    assunto='Pedido n° ' + nfe.Pedido if controleInterno(int(nfe.Pedido)) else 'Emissão de NFe n° ' + str(int(nfe.ide_nNF)),
                    email_body=corpo_email,
                    body_format='plain',
                    attachments=anexos,
                    data=datetime.now(),
                    status=False
                )
            else:
                novo_email = EmailsAEnviar.objects.using(db).get_or_create(
                    email_to=nfe.dest_eMail.replace(';', ','),
                    # email_to='renan@lanmax.com.br',
                    email_cc=cc,
                    assunto='Pedido n° ' + nfe.Pedido if controleInterno(int(nfe.Pedido)) else 'Emissão de NFe n° ' + str(int(nfe.ide_nNF)),
                    email_body=corpo_email,
                    body_format='plain',
                    attachments=anexos,
                    data=datetime.now(),
                    status=False
                )

            nfe.ECFRef_mod = 0
            nfe.save()
            nfe.refresh_from_db()

            return JsonResponse({'erro': False, 'mensagem': 'E-mail criado com sucesso!'})
        else:
            return JsonResponse({'erro': True, 'mensagem': 'Anexos não encontrado!'})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Ocorreu um erro ao gerar o Orçamento PDF!'})

@xframe_options_exempt
def gerar_cupom(request, empresa_filial, id_nfe):
    try:
        empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
        nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
        nome_tabela_itens = apps.get_model('nfe_util', empresa.TabelaItens)
    except Empresa.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})

    try:
        nfe = nome_tabela.objects.get(id_nfe=id_nfe)
        nfe_itens = nome_tabela_itens.objects.filter(id_nfe=id_nfe).order_by('id_item')
    except nome_tabela.DoesNotExist:
        return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!'})
    
    if int(nfe.ide_mod) != 65:
        return JsonResponse({'erro': True, 'mensagem': 'Pedido não é cupom!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    if 'Lote' in nfe.status_sefaz or nfe.status_sefaz == 'NFe não enviada':
        return JsonResponse({'erro': True, 'mensagem': 'Cupom não foi emitido!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    if not nfe_itens:
        return JsonResponse({'erro': True, 'mensagem': 'Itens da Nota Fiscal não encontrada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    if nfe.ide_serie == 0:
        return JsonResponse({'erro': True, 'mensagem': 'Pedido é Controle Interno!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    diretorio = Diretorio.objects.filter(CNPJ=empresa.emit_CNPJ, TipoArquivo='xmlAutorizadoNFCe').first()
    xml_autorizado = Path(diretorio.Diretorio + nfe.ide_nNF + '-procNFe.xml')

    if not xml_autorizado.exists():
        return JsonResponse({'erro': True, 'mensagem': 'Arquivo XML Autorizado não encontrado!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    
    # pasta_cupons = os.path.join(settings.BASE_DIR, 'static', 'relatorios')
    # nome_cupom = get_path_repo(nfe, empresa) + f'cupom_{nfe.ide_nNF}.pdf'
    
    # if Path(nome_cupom).is_file():
        # impressora = ''

        # win32api.ShellExecute(
        #     0,
        #     'printto',
        #     nome_cupom,
        #     f'"{impressora}"',
        #     '.',
        #     0
        # )

        # return JsonResponse({'erro': False, 'status': 0, 'mensagem': 'Impressora'})

    cursor = connection.cursor()

    cursor.execute('SELECT fp.Descricao,f.pagamento_vPag FROM FormasPagto_NFE f INNER JOIN FormasPagto fp ON f.pagamento_tPag = fp.Codigo WHERE id_nfe = %s AND ide_serie = %s ORDER BY f.pagamento_nForma', [nfe.id_nfe, nfe.ide_serie,])

    rows = cursor.fetchall()

    keys = ('descricao', 'valor')
    formas_pagto = []

    for row in rows:
        formas_pagto.append(dict(zip(keys, row)))
    
    if nfe.ide_mod != 65:
        return JsonResponse({'erro': True, 'mensagem': 'Não é cupom!'})
    
    pasta_cupons = os.path.join(settings.BASE_DIR, 'static', 'relatorios')
    nome_cupom = os.path.join(pasta_cupons, f'cupom_{nfe.ide_nNF}.pdf')

    desenhar_cupom(empresa, nfe, nfe_itens, formas_pagto)

    # pasta_boletos = os.path.join(settings.BASE_DIR, 'static', 'boletos')
    # nome_boleto = os.path.join(pasta_boletos, f'boleto_{nfe.ide_nNF}.pdf')

    # shutil.copy(nome_arquivo, nome_boleto)

    with open(nome_cupom, "rb") as f:
        buffer = BytesIO(f.read())

    # return JsonResponse({'erro': False, 'arquivo': nome_arquivo, 'mensagem': 'Boleto gerado com sucesso!'})
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{nome_cupom}"'
    response.write(buffer.getvalue())
    return response

@csrf_exempt
def calcular_formas_pagto(request):
    if request.method == 'POST':
        id_nfe = request.POST.get('id_nfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!', 'formas_pagto': {}})
        
        try:
            nfe = nome_tabela.objects.get(id_nfe=id_nfe)
        except nome_tabela.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!', 'formas_pagto': {}})
        
        if int(nfe.ide_serie) == 0:
            return JsonResponse({'erro': True, 'mensagem': 'Pedido é Controle Interno!', 'formas_pagto': {}})
        
        if 'Aut' in nfe.status_sefaz or 'Carta' in nfe.status_sefaz or 'Canc' in nfe.status_sefaz:
            return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal já foi emitida!', 'formas_pagto': {}})
        
        cursor = connection.cursor()

        if int(nfe.Pedido) < 100000000:
            cursor.execute("EXEC Base_NFE.dbo.setFormasPagto_NFE_GM %s, %s", [id_nfe, empresa.ide_serie])
        else:
            cursor.execute("EXEC Base_NFE.dbo.setFormasPagto_NFE %s, %s", [id_nfe, empresa.ide_serie])

        result = cursor.fetchone()
        connection.commit()

        nfe.refresh_from_db()

        nfe_lista = list(nome_tabela.objects.filter(id_nfe=id_nfe).values('id_nfe', 'ide_serie', 'status_sefaz', 'cobr_nFat', 'cobr_vLiq', 'cobr_vOrig'))

        try:
            formas_pagto = list(FormasPagto_NFE.objects.filter(id_nfe=id_nfe, ide_serie=empresa.ide_serie).values('id_nfe', 'ide_serie', 'pagamento_nForma', 'pagamento_indPag_Opc', 'pagamento_tPag__Descricao', 'pagamento_vPag'))
        except FormasPagto_NFE.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Formas de Pagto não encontrada!', 'formas_pagto': {}})

        return JsonResponse({'erro': False, 'mensagem': 'Cálculo das Formas de Pagto realizado com sucesso!', 'formas_pagto': formas_pagto, 'nfe': nfe_lista[0]}, safe=False)
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método não permitido!', 'formas_pagto': {}})
    
@csrf_exempt
def calcular_totais_nfe(request):
    if request.method == 'POST':
        id_nfe = request.POST.get('id_nfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!', 'formas_pagto': {}})
        
        try:
            nfe = nome_tabela.objects.get(id_nfe=id_nfe)
        except nome_tabela.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!', 'formas_pagto': {}})
        
        cursor = connection.cursor()
        cursor.execute("EXEC Base_NFE.dbo.setTotalNF %s, %s", [id_nfe, empresa.emit_CNPJ])
        connection.commit()

        nfe = nome_tabela.objects.filter(id_nfe=id_nfe).values(
            'TotalICMS_vBC',
            'TotalICMS_vIPI',
            'TotalICMS_vOutro',
            'TotalICMS_vTotTrib',
            'IBSCBSTot_vBCIBSCBS',
            'TotalICMS_vNF',
            'TotalICMS_vICMS',
            'TotalICMS_vPIS',
            'TotalICMS_vFrete',
            'TotalICMS_vICMSUFDest_Opc',
            'IBSTot_vIBS_UF',
            'totalRTC_vNFTot',
            'TotalICMS_vBCST',
            'TotalICMS_vCOFINS',
            'TotalICMS_vSeg',
            'TotalICMS_vICMSUFRemet_Opc',
            'IBSTot_vIBS',
            'TotalICMS_vST',
            'TotalICMS_vProd',
            'TotalICMS_vDesc',
            'TotalICMS_vFCPUFDest_Opc',
            'CBSTot_vCBS'
        ).first()

        return JsonResponse({'erro': False, 'mensagem': 'Totais da NF-e calculados com sucesso!', 'nfe': nfe}, safe=False)
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método não permitido!', 'nfe': {}})
    
@csrf_exempt
def acerta_nfe(request):
    if request.method == 'POST':
        id_nfe = request.POST.get('id_nfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')
        tipo = request.POST.get('tipo', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            nome_tabela = apps.get_model('nfe_util', empresa.Tabela)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})
        
        try:
            nfe = nome_tabela.objects.get(id_nfe=id_nfe)
        except nome_tabela.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Nota Fiscal não encontrada!'})

        cursor = connection.cursor()

        cursor.execute("SELECT TOP 1 usuario FROM NFe_Auditoria_400 WHERE pedido = %s AND NF = %s AND Status = %s AND usuario NOT IN(%s,%s) ORDER BY data_historico DESC", [nfe.Pedido, nfe.ide_nNF, 'NFe não enviada', 'sa', 'srv-nfe'])
        result = cursor.fetchone()

        if tipo.lower() == 'autorizado':
            if nfe.status_sefaz != 'NFe não enviada' and 'Lote' not in nfe.status_sefaz and 'Aut' not in nfe.status_sefaz:
                return JsonResponse({'erro': True, 'mensagem': 'Não foi possível acertar a NF-e! Verifique o status da NF-e!'})

            diretorio = Diretorio.objects.filter(CNPJ=empresa.emit_CNPJ, TipoArquivo='xmlAutorizado').first()
            xml_autorizado = Path(diretorio.Diretorio + nfe.ide_nNF + '-procNFe.xml')

            if not Path(xml_autorizado).is_file():
                return JsonResponse({'erro': True, 'mensagem': 'Arquivo XML Autorizado não encontrado!'})
            
            cursor.execute("EXEC AS LOGIN=%s; EXEC Base_NFE.dbo.acertaNFe %s, %s", [result[0], diretorio.Diretorio, nfe.ide_nNF + '-procNFe.xml'])

            if int(nfe.ide_mod) == 65:
                cursor.execute("EXEC AS LOGIN=%s; EXEC Lanmax.dbo.Pedido_07Fatura %s, %s, %s", [result[0], nfe.Pedido, nfe.ide_nNF, 65])
            elif int(nfe.ide_mod) == 55:
                if int(nfe.Pedido) < 100000000:
                    cursor.execute("EXEC AS LOGIN=%s; EXEC GreenMotor.dbo.Pedido_07Fatura %s, %s", [result[0], nfe.Pedido, nfe.ide_nNF])
                else:
                    cursor.execute("EXEC AS LOGIN=%s; EXEC Lanmax.dbo.Pedido_07Fatura %s, %s", [result[0], nfe.Pedido, nfe.ide_nNF])
        elif tipo.lower() == 'cce':
            if 'Aut' not in nfe.status_sefaz and 'Carta' not in nfe.status_sefaz:
                return JsonResponse({'erro': True, 'mensagem': 'Não foi possível acertar a NF-e! Verifique o status da NF-e!'})
            
            diretorio = Diretorio.objects.filter(CNPJ=empresa.emit_CNPJ, TipoArquivo='xmlcce').first()
            xml_cce = Path(diretorio.Diretorio + nfe.ide_nNF + '-procCCe.xml')

            if not Path(xml_cce).is_file():
                return JsonResponse({'erro': True, 'mensagem': 'Arquivo XML CC-e não encontrado!'})
            
            cursor.execute("EXEC AS LOGIN=%s; EXEC Base_NFE.dbo.acertaNFe_CCE %s, %s", [result[0], diretorio.Diretorio, nfe.ide_nNF + '-procCCe.xml'])
        elif tipo.lower() == 'cancelado':
            if 'Aut' not in nfe.status_sefaz and 'Carta' not in nfe.status_sefaz and 'Canc' not in nfe.status_sefaz:
                return JsonResponse({'erro': True, 'mensagem': 'Não foi possível acertar a NF-e! Verifique o status da NF-e!'})
            
            diretorio = Diretorio.objects.filter(CNPJ=empresa.emit_CNPJ, TipoArquivo='xmlCancelado').first()
            xml_cancelado = Path(diretorio.Diretorio + nfe.ide_nNF + '-procCancNFe.xml')

            if not Path(xml_cancelado).is_file():
                return JsonResponse({'erro': True, 'mensagem': 'Arquivo XML Cancelado não encontrado!'})
            
            cursor.execute("EXEC AS LOGIN=%s; EXEC Base_NFE.dbo.acertaNFe_Cancelamento %s, %s", [result[0], diretorio.Diretorio, nfe.ide_nNF + '-procCancNFe.xml'])

        connection.commit()
        cursor.execute('REVERT;')
        nfe.refresh_from_db()

        nfe_lista = list(nome_tabela.objects.filter(id_nfe=id_nfe).values('id_nfe', 'status_sefaz', 'cStat', 'xMotivo', 'nProt', 'nProtEvento', 'digVal', 'dhRecbto', 'tpEvento'))

        return JsonResponse({'erro': False, 'mensagem': 'Acerto realizado com sucesso!', 'nfe': nfe_lista[0]}, safe=False)
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método não permitido!'})

@login_required
def criar_manifesto(request, cod_empresa=None):
    if cod_empresa:
        try:
            empresa = Empresa.objects.get(EmpresaFilial=cod_empresa)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa inexistente!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

        modelo_mdfe = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
        mdfe_maximo = str(int(modelo_mdfe.objects.aggregate(Max('ide_nMDF'))['ide_nMDF__max'])+1).zfill(9)

        novo_manifesto = modelo_mdfe.objects.get_or_create(
            ide_serie = empresa.ide_serie,
            ide_nMDF = mdfe_maximo
        )
    else:
        return JsonResponse({'erro': True, 'mensagem': f'Empresa não informada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

    return JsonResponse({'erro': False, 'mensagem': f'Manifesto {mdfe_maximo} criado!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

@csrf_exempt
def consultar_manifesto(request, cod_empresa):
    if request.method == 'POST':
        chave_acesso = request.POST.get('chave_acesso', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=cod_empresa)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'status': 0, 'mensagem': 'Empresa inexistente!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

        if chave_acesso:
            status, xml, retorno = consulta_mdfe(empresa, chave_acesso)

            return JsonResponse({'erro': False, 'status': status, 'mensagem': retorno}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
        else:
            return JsonResponse({'erro': True, 'mensagem': 'Chave de Acesso não informada!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválida!'}, json_dumps_params={'indent': 4, 'ensure_ascii': False})

@csrf_exempt
def inserir_nfe_manifesto(request):
    if request.method == 'POST':
        id_mdfe = request.POST.get('id_mdfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')
        cod_pedido = request.POST.get('pedido', '')

        if int(cod_pedido) < 100000000 and int(cod_pedido) > 0:
            db = 'greenmotor'
        else:
            db = 'lanmax'

        try:
            pedido = Pedido.objects.using(db).get(cod_pedido=cod_pedido)
        except Pedido.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Pedido não encontrado!'})

        try:
            empresa_pedido = Empresa.objects.get(EmpresaFilial=pedido.empresa_filial.empresa_filial)
            tabela_nfe = apps.get_model('nfe_util', empresa_pedido.Tabela)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            tabela_mdfe = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})

        try:
            nfe = tabela_nfe.objects.filter(Pedido=cod_pedido).first()
        except tabela_nfe.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'NF-e não encontrada!'})

        if 'Autorizado' not in nfe.status_sefaz and 'Carta' not in nfe.status_sefaz:
            return JsonResponse({'erro': True, 'mensagem': 'NF-e não foi emitida!'})
        
        try:
            mdfe = tabela_mdfe.objects.get(id_mdfe=id_mdfe)
        except tabela_mdfe.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto não encontrado!'})

        chave_nfe = MDFe_ChaveNFe.objects.filter(id_mdfe=mdfe.id_mdfe, ide_serie=empresa.ide_serie, chave_nfe=nfe.chave_acesso).count()

        if chave_nfe > 0:
            return JsonResponse({'erro': True, 'mensagem': 'NF-e já existe nesse manifesto!'})

        if mdfe.status != 'MDFe não enviada':
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto já foi emitido!'})

        nova_chave_mdfe, created = MDFe_ChaveNFe.objects.get_or_create(
            id_mdfe = mdfe.id_mdfe,
            ide_serie = mdfe.ide_serie,
            chave_nfe = nfe.chave_acesso,
            cMunCarrega = empresa.emit_cMun,
            xMunCarrega = empresa.emit_xMun,
            cMunDescarrega = nfe.dest_cMun,
            xMunDescarrega = nfe.dest_xMun,
            ValorNFe = round(nfe.TotalICMS_vNF, 2),
            PesoNFe = round(nfe.vol_pesoB, 4),
        )

        novo_registro = model_to_dict(nova_chave_mdfe)

        if created:
            nfes = MDFe_ChaveNFe.objects.filter(id_mdfe=mdfe.id_mdfe, ide_serie=mdfe.ide_serie)
            total_nfe = MDFe_ChaveNFe.objects.filter(id_mdfe=mdfe.id_mdfe, ide_serie=mdfe.ide_serie).aggregate(valor_total=Sum('ValorNFe'))['valor_total'] or 0
            peso_total = MDFe_ChaveNFe.objects.filter(id_mdfe=mdfe.id_mdfe, ide_serie=mdfe.ide_serie).aggregate(peso_total=Sum('PesoNFe'))['peso_total'] or 0
            qtd_nfe = 0
            infcpl = ''

            for n in nfes:
                qtd_nfe += 1
                infcpl += 'NFE - ' + n.chave_nfe + ' / '

            mdfe.total_qNFe_Opc = qtd_nfe
            mdfe.total_vCarga = round(total_nfe, 2)
            mdfe.total_qCarga = round(peso_total, 4)
            mdfe.infCpl_Opc = infcpl
            mdfe.save()
            mdfe.refresh_from_db()

            total_nfe = f"{total_nfe:,.2f}"
            peso_total = f"{peso_total:,.4f}"

            total_nfe_formatado = total_nfe.replace(',', '#').replace('.', ',').replace('#', '.')
            peso_total_formatado = peso_total.replace(',', '#').replace('.', ',').replace('#', '.')

            return JsonResponse({'erro': False, 'registro': novo_registro, 'valor_total': total_nfe_formatado, 'peso_total': peso_total_formatado, 'info_compl': infcpl, 'mensagem': 'NF-e inserida no manifesto!'})
        else:
            return JsonResponse({'erro': True, 'mensagem': 'Ocorreu um erro ao criar um novo registro!'})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

@csrf_exempt
def excluir_nfe_manifesto(request, id):
    if request.method == 'POST':
        id_mdfe = request.POST.get('id_mdfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            nome_tabela = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})
        
        try:
            mdfe = nome_tabela.objects.get(id_mdfe=id_mdfe)
        except nome_tabela.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto não encontrado!'})

        if mdfe.status != 'MDFe não enviada':
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto já foi emitido!'})

        try:
            nfe_mdfe = MDFe_ChaveNFe.objects.get(id=id)
        except MDFe_ChaveNFe.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'NF-e não encontrada!'})

        qtd_deletada, detalhes = nfe_mdfe.delete()

        nfes = MDFe_ChaveNFe.objects.filter(id_mdfe=mdfe.id_mdfe, ide_serie=mdfe.ide_serie)
        total_nfe = MDFe_ChaveNFe.objects.filter(id_mdfe=mdfe.id_mdfe, ide_serie=mdfe.ide_serie).aggregate(valor_total=Sum('ValorNFe'))['valor_total'] or 0
        peso_total = MDFe_ChaveNFe.objects.filter(id_mdfe=mdfe.id_mdfe, ide_serie=mdfe.ide_serie).aggregate(peso_total=Sum('PesoNFe'))['peso_total'] or 0
        qtd_nfe = 0
        infcpl = ''

        for n in nfes:
            qtd_nfe += 1
            infcpl += 'NFE - ' + n.chave_nfe + ' / '

        print(round(total_nfe, 2), round(peso_total, 4))

        mdfe.total_qNFe_Opc = qtd_nfe
        mdfe.total_vCarga = round(total_nfe, 2)
        mdfe.total_qCarga = round(peso_total, 4)
        mdfe.infCpl_Opc = infcpl
        mdfe.save()
        mdfe.refresh_from_db()

        if qtd_deletada > 0:
            total_nfe = f"{total_nfe:,.2f}"
            peso_total = f"{peso_total:,.4f}"
            total_nfe_formatado = total_nfe.replace(',', '#').replace('.', ',').replace('#', '.')
            peso_total_formatado = peso_total.replace(',', '#').replace('.', ',').replace('#', '.')
            
            return JsonResponse({'erro': False, 'valor_total': total_nfe_formatado, 'peso_total': peso_total_formatado, 'info_compl': infcpl, 'mensagem': 'NF-e excluída com sucesso!'})
        else:
            return JsonResponse({'erro': True, 'mensagem': detalhes})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

@csrf_exempt
def inserir_percurso_manifesto(request):
    if request.method == 'POST':
        id_mdfe = request.POST.get('id_mdfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')
        uf = request.POST.get('uf', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            tabela_mdfe = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
            tabela_nfe = apps.get_model('nfe_util', empresa.Tabela)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})
        
        try:
            mdfe = tabela_mdfe.objects.get(id_mdfe=id_mdfe)
        except tabela_mdfe.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto não encontrado!'})

        if mdfe.status != 'MDFe não enviada':
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto já foi emitido!'})

        proxima_ordem = int(MDFe_Percursos.objects.filter(id_mdfe=mdfe.id_mdfe, ide_serie=mdfe.ide_serie).aggregate(Max('ordem'))['ordem__max'] or 0)+1

        nova_percurso, created = MDFe_Percursos.objects.get_or_create(
            id_mdfe = mdfe.id_mdfe,
            ide_serie = mdfe.ide_serie,
            uf = uf,
            ordem = proxima_ordem,
        )

        novo_registro = model_to_dict(nova_percurso)

        if created:
           return JsonResponse({'erro': False, 'registro': novo_registro, 'mensagem': 'NF-e inserida no manifesto!'})
        else:
            return JsonResponse({'erro': True, 'mensagem': 'Ocorreu um erro ao criar um novo registro!'})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

@csrf_exempt
def excluir_percurso_manifesto(request, id):
    if request.method == 'POST':
        id_mdfe = request.POST.get('id_mdfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            nome_tabela = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})
        
        try:
            mdfe = nome_tabela.objects.get(id_mdfe=id_mdfe)
        except nome_tabela.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto não encontrado!'})

        if mdfe.status != 'MDFe não enviada':
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto já foi emitido!'})

        try:
            percurso_mdfe = MDFe_Percursos.objects.get(id=id)
        except MDFe_Percursos.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Percurso não encontrado!'})

        qtd_deletada, detalhes = percurso_mdfe.delete()

        if qtd_deletada > 0:
            return JsonResponse({'erro': False, 'mensagem': 'Percurso excluído com sucesso!'})
        else:
            return JsonResponse({'erro': True, 'mensagem': detalhes})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

@csrf_exempt
def transmitir_manifesto(request):
    if request.method == 'POST':
        id_mdfe = request.POST.get('id_mdfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            nome_tabela = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})
        
        try:
            mdfe = nome_tabela.objects.get(id_mdfe=id_mdfe)
        except nome_tabela.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto não encontrado!'})

        if mdfe.status != 'MDFe não enviada':
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto já foi emitido!'})

        if mdfe.ide_UFIni is None or mdfe.ide_UFIni == '':
            return JsonResponse({'erro': True, 'mensagem': 'UF Início não foi informada!'})

        if mdfe.ide_UFFim is None or mdfe.ide_UFFim == '':
            return JsonResponse({'erro': True, 'mensagem': 'UF Fim não foi informada!'})

        mdfe_chaves = MDFe_ChaveNFe.objects.filter(id_mdfe=id_mdfe, ide_serie=empresa.ide_serie)

        if mdfe_chaves.count() == 0:
            return JsonResponse({'erro': True, 'mensagem': 'Nenhuma NF-e foi informada!'})

        mdfe_percurso = MDFe_Percursos.objects.filter(id_mdfe=id_mdfe, ide_serie=empresa.ide_serie)

        if mdfe_percurso.count() == 0:
            return JsonResponse({'erro': True, 'mensagem': 'Percurso não foi informado!'})

        if not mdfe.id_condutor_id:
            return JsonResponse({'erro': True, 'mensagem': 'Motorista não foi informado!'})

        if not mdfe.id_veiculo_id:
            return JsonResponse({'erro': True, 'mensagem': 'Veículo não foi informado!'})
        
        return JsonResponse({'erro': False, 'mensagem': 'Transmissão realizada com sucesso!'})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

@csrf_exempt
def encerrar_manifesto(request):
    if request.method == 'POST':
        id_mdfe = request.POST.get('id_mdfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            nome_tabela = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})
        
        try:
            mdfe = nome_tabela.objects.get(id_mdfe=id_mdfe)
        except nome_tabela.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto não encontrado!'})

        if 'Aut' not in mdfe.status:
            return JsonResponse({'erro': True, 'mensagem': 'Não é possível encerrar um manifesto que não está com status AUTORIZADO!'})

        status = encerrar_mdfe(empresa, mdfe)

        if status == 135:
            return JsonResponse({'erro': False, 'mensagem': 'Encerramento realizado com sucesso!'})
        else:
            return JsonResponse({'erro': True, 'mensagem': 'Ocorreu um erro ao tentar encerrar o manifesto!'})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

@csrf_exempt
def cancelar_manifesto(request):
    if request.method == 'POST':
        id_mdfe = request.POST.get('id_mdfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            nome_tabela = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})
        
        try:
            mdfe = nome_tabela.objects.get(id_mdfe=id_mdfe)
        except nome_tabela.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto não encontrado!'})

        if 'Aut' not in mdfe.status:
            return JsonResponse({'erro': True, 'mensagem': 'Não é possível cancelar um manifesto que não está com status AUTORIZADO!'})

        status = cancelar_mdfe(empresa, mdfe)

        if status == 135:
            pass
        
        return JsonResponse({'erro': False, 'mensagem': 'Cancelamento realizado com sucesso!'})
    else:
        return JsonResponse({'erro': True, 'mensagem': 'Método de requisição inválido!'})

@csrf_exempt
def consolida_manifesto(request):
    if request.method == 'POST':
        id_mdfe = request.POST.get('id_mdfe', 0)
        empresa_filial = request.POST.get('empresa_filial', '')

        try:
            empresa = Empresa.objects.get(EmpresaFilial=empresa_filial)
            nome_tabela = apps.get_model('mdfe_util', empresa.Tabela_MDFe)
        except Empresa.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Empresa não encontrada!'})
        
        try:
            mdfe = nome_tabela.objects.get(id_mdfe=id_mdfe)
        except nome_tabela.DoesNotExist:
            return JsonResponse({'erro': True, 'mensagem': 'Manifesto não encontrado!'})

        # if mdfe.status != 'MDFe não enviada':
        #     return JsonResponse({'erro': True, 'mensagem': 'Manifesto já foi emitido!'})
        
        consolida_mdfe(empresa, mdfe)

        return JsonResponse({'erro': False, 'mensagem': 'sucesso'})

        # if status == 5601:
        #     return JsonResponse({'erro': False, 'mensagem': msg_resultado, 'chave_mdfe': chave_mdfe})
        # else:
        #     return JsonResponse({'erro': True, 'mensagem': msg_resultado})