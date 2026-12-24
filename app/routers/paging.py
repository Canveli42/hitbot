"""Load one window at a time without hiding older records."""
SIZE = 100

def window(request):
    try:
        page=int(request.query_params.get('page','1'))
        if page<1 or (page*SIZE).bit_length()>63:
            page=1
    except ValueError:
        page=1
    return {'page':page,'offset':(page-1)*SIZE,'count':SIZE+1}

def nav(w,rows):
    return {'page':w['page'],'more':len(rows)>SIZE}
