from flask import Flask, render_template, redirect, url_for, request, abort, flash
from flask_bootstrap import Bootstrap5
import forms

app = Flask(__name__)

app.config.from_mapping(
    SECRET_KEY = 'secret_key_just_for_dev_environment',
    BOOTSTRAP_BOOTSWATCH_THEME = 'pulse'
)

from db import db, Todo, List, insert_sample  # (1.)

bootstrap = Bootstrap5(app)

@app.route('/')
@app.route('/index')
def index():
    return redirect(url_for('todos'))

@app.route('/todos/', methods=['GET', 'POST'])
def todos():
    form = forms.CreateTodoForm()
    if request.method == 'GET':
        todos = db.session.execute(db.select(Todo).order_by(Todo.id)).scalars()  # !!
        return render_template('todos.html', todos=todos, form=form)
    else:  # request.method == 'POST'
        if form.validate():
            todo = Todo(description=form.description.data)  # !!
            db.session.add(todo)  # !!
            db.session.commit()  # !!
            flash('Todo has been created.', 'success')
        else:
            flash('No todo creation: validation error.', 'warning')
        return redirect(url_for('todos'))

@app.route('/todos/<int:id>', methods=['GET', 'POST'])
def todo(id):
    todo = db.session.get(Todo, id)  # !!
    form = forms.TodoForm(obj=todo)  # (2.)  # !!
    if request.method == 'GET':
        if todo:
            if todo.lists: form.list_id.data = todo.lists[0].id  # (3.)  # !!
            choices = db.session.execute(db.select(List).order_by(List.name)).scalars()  # !!
            form.list_id.choices = [(0, 'List?')] + [(c.id, c.name) for c in choices]  # !!
            return render_template('todo.html', form=form)
        else:
            abort(404)
    else:  # request.method == 'POST'
        if form.method.data == 'PATCH':
            if form.validate():
                form.populate_obj(todo)  # (4.)
                todo.populate_lists([form.list_id.data])  # (5.)  # !!
                db.session.add(todo)  # !!
                db.session.commit()  # !!
                flash('Todo has been updated.', 'success')
            else:
                flash('No todo update: validation error.', 'warning')
            return redirect(url_for('todo', id=id))
        elif form.method.data == 'DELETE':
            db.session.delete(todo)  # !!
            db.session.commit()  # !!
            flash('Todo has been deleted.', 'success')
            return redirect(url_for('todos'), 303)
        else:
            flash('Nothing happened.', 'info')
            return redirect(url_for('todo', id=id))

@app.route('/lists/')
def lists():
    lists = db.session.execute(db.select(List).order_by(List.name)).scalars()  # (6.)  # !!
    return render_template('lists.html', lists=lists)

@app.route('/lists/<int:id>')
def list(id):
    list = db.session.get(List, id)  # !!
    if list is not None:
        return render_template('list.html', list=list)
    else:
        return redirect(url_for('lists'))

@app.route('/insert/sample')
def run_insert_sample():
    insert_sample()
    return 'Database flushed and populated with some sample data.'

@app.errorhandler(404)
def http_not_found(e):
    return render_template('404.html'), 404

@app.errorhandler(500)
def http_internal_server_error(e):
    return render_template('500.html'), 500

@app.get('/faq/<css>')
@app.get('/faq/', defaults={'css': 'default'})
def faq(css):
    return render_template('faq.html', css=css)

@app.get('/ex/<int:id>')
@app.get('/ex/', defaults={'id':1})
def ex(id):
    if id == 1:
        return render_template('ex1.html')
    elif id == 2:
        return render_template('ex2.html')
    else:
        abort(404)


from pathlib import Path
from openapi_core import OpenAPI
from openapi_core.contrib.flask.decorators import FlaskOpenAPIViewDecorator

assert app.static_folder is not None
openapi = OpenAPI.from_path(Path(app.static_folder) / "api" / "openapi.yaml")
openapi_validated = FlaskOpenAPIViewDecorator(openapi, response_cls=None)

def todo_to_dict(todo):
    return {
        'id': todo.id,
        'complete': todo.complete,
        'description': todo.description,
    }

def api_error(title, status, detail, headers=None):
    return {
        'title': title,
        'status': status,
        'detail': detail,
    }, status, headers or {}


app.config.from_mapping(TODO_API_TOKEN='my-secret-token')

from functools import wraps
from hmac import compare_digest

def auth_required(func):
   @wraps(func)
   def wrapper(*args, **kwargs):
       scheme, _, token = request.headers.get('Authorization', '').partition(' ')
       if (scheme.lower() != 'bearer' or not token or
                not compare_digest(token.encode(), app.config['TODO_API_TOKEN'].encode())):
           return api_error(
               'Unauthorized', 401, 'Missing or invalid bearer token',
               {'WWW-Authenticate': 'Bearer realm="todo-api"'},
            )
       return func(*args, **kwargs)
   return wrapper


@app.route('/api/todos/', methods=['POST'])
@auth_required
@openapi_validated  # (1.)
def create_todo():
    data = request.openapi.body  # (2.)
    todo = Todo(
        complete=data.get('complete', False),
        description=data['description'],
    )
    db.session.add(todo)
    db.session.commit()

    return todo_to_dict(todo), 201, {  # (3.)
        'Location': url_for('get_todo', todoId=todo.id)  # (4.)
    }

@app.route('/api/todos/<int:todoId>')  # (5.)
@auth_required
@openapi_validated
def get_todo(todoId):
    todo = db.session.get(Todo, todoId)
    if todo is None:
        return api_error('Not found', 404, 'No such to-do item.')
    return todo_to_dict(todo)



app.config.from_mapping(CURSOR_SECRET='local-cursor-key-for-this-exercise')

from itsdangerous import URLSafeSerializer, BadData

cursor_serializer = URLSafeSerializer(app.config['CURSOR_SECRET'], 'todo-pagination')

def todo_page(stmt, endpoint):
    params = request.openapi.parameters.query
    complete = params.get('complete')  # (1.)
    limit = params.get('limit', 5)
    cursor = params.get('cursor')

    context = {
        'endpoint': endpoint,
        'complete': complete,
        'limit': limit,
    }
    
    if complete is not None:
        stmt = stmt.where(Todo.complete == complete)

    if cursor is not None:  # (2.)
        try:
            data = cursor_serializer.loads(cursor)
            if data['context'] != context:
                raise ValueError('Cursor belongs to a different query')
            stmt = stmt.where(Todo.id > data['after'])
        except (BadData, ValueError, KeyError, TypeError):
            return api_error('Invalid cursor', 400,
                             'Use a cursor from the pagination links.')

    stmt = stmt.order_by(Todo.id).limit(limit + 1)  # (3.)
    todos = db.session.execute(stmt).scalars().all()
    has_next = len(todos) > limit
    todos = todos[:limit]

    def page_url(cursor=None):
        args = {'limit': limit}
        if complete is not None:
            args['complete'] = str(complete).lower()
        if cursor is not None:
            args['cursor'] = cursor
        return url_for(endpoint, _external=True, **args)  # (4.)

    next_cursor = None
    if has_next:
        next_cursor = cursor_serializer.dumps({
            'context': context,
            'after': todos[-1].id,
        })

    return {  # (5.)
        'query': {'complete': complete, 'limit': limit},
        'items': [todo_to_dict(todo) for todo in todos],
        'self': page_url(cursor),
        'next': page_url(next_cursor) if has_next else None,
        'prev': None,
    }

@app.route('/api/todos/')
@auth_required
@openapi_validated
def list_todos():
    return todo_page(db.select(Todo), 'list_todos')